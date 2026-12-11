"""
email_drafter.py
=================

Phase N.9 — Email Drafting Module (Titan IMAP & Gmail REST API Draft Providers).

Responsibility:
---------------
Consumes a successful or fallback :class:`PersonalizedMessageResult` from Phase N.8 and creates a
DRAFT email in Titan Email IMAP or Gmail REST API depending on configured EMAIL_PROVIDER.

Security & Safety Principles:
-----------------------------
- DRAFT ONLY: Never calls SMTP send or users.messages.send.
- Recipient Safety: Uses recipient email directly from `PersonalizedMessageResult.email`.
- Current-Run Artifact Isolation: Attaches visual artifacts (`generated_thumbnail_image_path`, `before_after_image_path`, `youtube_mockup_image_path`)
  belonging strictly to the current video_id.
- Public/Local API: Standard MIME encoding (`email.mime`) + `imaplib` SSL / `requests` REST HTTP API.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import base64
from datetime import datetime, timezone
from email.header import Header, decode_header
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from dataclasses import dataclass, field
import imaplib
import io
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger
import requests

from modules.config import (
    COMMON_OUTREACH_DRAFT_FOLDER,
    DEFAULT_QA_DIR,
    EMAIL_PROVIDER,
    resolve_runtime_qa_dir,
    TITAN_DRAFTS_FOLDER,
    TITAN_DRAFTS_INDIAN_FOLDER,
    TITAN_DRAFTS_INTL_FOLDER,
    TITAN_DRAFTS_REVIEW_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
    TITAN_MAX_RETRIES,
    TITAN_RETRY_BACKOFF_SECONDS,
    TITAN_SOCKET_TIMEOUT,
)
from modules.models import EmailDraftInput, EmailDraftResult, PersonalizedMessageResult
from modules.personalized_message import normalize_and_append_signature

# Canonical Territory States
TERRITORY_INDIA = "INDIA"
TERRITORY_INTERNATIONAL = "INTERNATIONAL"
TERRITORY_UNKNOWN = "UNKNOWN"

# Target Folder Routing Table (Unified to ONE common draft destination)
TERRITORY_FOLDER_MAP: Dict[str, str] = {
    TERRITORY_INDIA: COMMON_OUTREACH_DRAFT_FOLDER,
    TERRITORY_INTERNATIONAL: COMMON_OUTREACH_DRAFT_FOLDER,
    TERRITORY_UNKNOWN: COMMON_OUTREACH_DRAFT_FOLDER,
}


@dataclass(frozen=True)
class CreatorTerritoryClassification:
    """
    Strongly-typed auditable record of creator territory classification outcome.
    Note: Target draft folder is unified to COMMON_OUTREACH_DRAFT_FOLDER across all territories.
    Territory classification is retained exclusively for creator personalization, language,
    timezone, and analytics.
    """
    territory: str  # "INDIA", "INTERNATIONAL", or "UNKNOWN"
    target_folder: str = COMMON_OUTREACH_DRAFT_FOLDER
    confidence: str = "HIGH"  # "HIGH", "MEDIUM", or "LOW"
    source: str = "unresolved_insufficient_evidence"
    evidence: List[str] = field(default_factory=list)
    resolution_reason: str = ""
    country_code: Optional[str] = None
    details: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "territory": self.territory,
            "confidence": self.confidence,
            "source": self.source,
            "evidence": list(self.evidence),
            "resolution_reason": self.resolution_reason,
            "target_folder": self.target_folder,
            "country_code": self.country_code,
            "details": self.details or self.resolution_reason,
        }


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# High-Precision Geographic Place Entities & Administrative Signals
# ---------------------------------------------------------------------------

_INDIA_ADMIN_ENTITIES = [
    # Explicit Country
    r"\b(?:india|bharat|hindustan)\b",
    # States & Union Territories
    r"\b(?:andhra\s+pradesh|arunachal\s+pradesh|assam|bihar|chhattisgarh|goa|gujarat|haryana|himachal\s+pradesh|jharkhand|karnataka|kerala|madhya\s+pradesh|maharashtra|manipur|meghalaya|mizoram|nagaland|odisha|orissa|punjab|rajasthan|sikkim|tamil\s+nadu|telangana|tripura|uttar\s+pradesh|uttarakhand|west\s+bengal)\b",
    r"\b(?:delhi|new\s+delhi|chandigarh|ladakh|jammu\s*&\s*kashmir|jammu\s+and\s+kashmir|puducherry|pondicherry)\b",
    # Major Cities & Administrative Hubs
    r"\b(?:mumbai|bombay|bangalore|bengaluru|hyderabad|chennai|madras|kolkata|calcutta|pune|ahmedabad|jaipur|surat|lucknow|kanpur|nagpur|indore|thane|bhopal|visakhapatnam|vizag|patna|vadodara|baroda|ghaziabad|ludhiana|agra|nashik|faridabad|meerut|rajkot|varanasi|banaras|kashi|srinagar|aurangabad|dhanbad|amritsar|navi\s+mumbai|allahabad|prayagraj|ranchi|howrah|coimbatore|jabalpur|gwalior|vijayawada|jodhpur|madurai|raipur|kota|guwahati|solapur|hubli|mysore|mysuru|tiruchirappalli|trichy|bareilly|aligarh|tiruppur|gurgaon|gurugram|noida|greater\s+noida|dehradun|shimla|manali|rishikesh|haridwar|dharamshala|udaipur|jaisalmer|kochi|cochin|trivandrum|thiruvananthapuram|kozhikode|calicut|mangalore|mangaluru|belgaum|belagavi|udupi)\b",
]

_INTL_ADMIN_ENTITIES = [
    # Explicit Countries
    r"\b(?:united\s+states|usa|u\.s\.a\.|america|united\s+kingdom|uk|u\.k\.|great\s+britain|britain|england|scotland|wales|canada|australia|new\s+zealand|germany|deutschland|france|japan|south\s+korea|korea|italy|spain|brazil|netherlands|holland|sweden|norway|denmark|finland|switzerland|austria|belgium|ireland|portugal|greece|poland|russia|mexico|south\s+africa|uae|united\s+arab\s+emirates|dubai|saudi\s+arabia|singapore|malaysia|indonesia|thailand|philippines|vietnam|myanmar|burma)\b",
    # Major International Cities & States
    r"\b(?:new\s+york|nyc|los\s+angeles|san\s+francisco|chicago|miami|houston|dallas|austin|seattle|boston|las\s+vegas|california|texas|florida|washington|ontario|toronto|vancouver|montreal|calgary|ottawa|london|manchester|edinburgh|glasgow|sydney|melbourne|brisbane|perth|auckland|wellington|tokyo|kyoto|osaka|seoul|busan|paris|berlin|munich|frankfurt|rome|milan|madrid|barcelona|amsterdam|stockholm|oslo|bangkok|phuket|bali|jakarta|manila|hanoi|saigon|ho\s+chi\s+minh)\b",
]

_COMPILED_INDIA_ADMIN = [re.compile(p, re.IGNORECASE) for p in _INDIA_ADMIN_ENTITIES]
_COMPILED_INTL_ADMIN = [re.compile(p, re.IGNORECASE) for p in _INTL_ADMIN_ENTITIES]

# Administrative Contact Markers
_INDIA_CONTACT_PATTERNS = [
    re.compile(r"\+91[\s\-]?[6-9]\d{9}"),
    re.compile(r"\b(?:pincode|pin\s*code|pin)\s*[:\-]?\s*[1-9]\d{5}\b", re.IGNORECASE),
]

# Explicit Creator Location Statement Patterns (Residence, Base, Studio, Office, Origin)
_CREATOR_LOCATION_STATEMENT_PATTERNS = [
    # "I live in Bihar", "We live in Mumbai", "team residing in Delhi", "vlogger living in Pune"
    re.compile(r"\b(?:i|we|channel|creator|vlogger|youtuber|team|author|host|family)\s+(?:am|is|are)?\s*(?:live|lives|living|reside|resides|residing|stay|stays|staying|based|headquartered|located|operating)\s+(?:in|at|out\s+of|from)\s+([^\.\n\r;,|]+)", re.IGNORECASE),
    # "based in Mumbai", "living in Bihar", "located in London", "studio in Delhi", "vlogger from Bihar", "creator from Toronto"
    re.compile(r"\b(?:based\s+in|living\s+in|residing\s+in|located\s+in|headquartered\s+in|operating\s+(?:in|from|out\s+of)|studio\s+(?:is\s+)?in|office\s+(?:is\s+)?in|hailing\s+from|vlogger\s+from|creator\s+from|youtuber\s+from|filmmaker\s+from)\s+([^\.\n\r;,|]+)", re.IGNORECASE),
    # "📍 Mumbai, India", "📌 London, UK", "🏠 Delhi", "🏢 Bangalore"
    re.compile(r"(?:📍|📌|🏠|🏢)\s*([^\.\n\r;,|]+)", re.IGNORECASE),
    # "Location: India", "Based: Mumbai", "Residence: California", "Origin: Delhi"
    re.compile(r"\b(?:location|based|residence|studio|office|city|country|hometown|origin|base)\s*[:\-]\s*([^\.\n\r;,|]+)", re.IGNORECASE),
    # "I am an Indian YouTuber", "We are Indian creators", "American vlogger"
    re.compile(r"\b(?:i\s+am|we\s+are)\s+(?:an?\s+)?(indian|american|british|canadian|australian|german|japanese)\s+(?:creator|vlogger|youtuber|filmmaker|developer|artist|family)", re.IGNORECASE),
]


def _extract_creator_location_evidence(
    text: Optional[str],
    is_location_field: bool = False,
) -> Tuple[List[str], List[str]]:
    """
    Extract verified creator-location evidence (e.g. 'I live in Bihar', 'Based in Mumbai', 'Studio in Delhi',
    structured location metadata, or +91/PIN contact markers).

    Explicitly EXCLUDES content-topic geography (e.g. 'Indian village', 'Exploring India', 'Desi food',
    video titles/tags/topics about India).

    Returns (india_evidence_list, intl_evidence_list).
    """
    if not text or not isinstance(text, str):
        return [], []
    cleaned = text.strip()
    if not cleaned:
        return [], []

    india_matches: List[str] = []
    intl_matches: List[str] = []

    # 1. Check administrative contact markers (e.g. +91 phone, Indian PIN code)
    for pat in _INDIA_CONTACT_PATTERNS:
        for m in pat.finditer(cleaned):
            matched_str = m.group(0).strip()
            if matched_str not in india_matches:
                india_matches.append(matched_str)

    # 2. If this is a dedicated location field or a short structured text (e.g. "Mumbai, India", "London, UK")
    words = cleaned.split()
    if is_location_field or (len(words) <= 5 and any(sep in cleaned for sep in (",", "|", "📍", "📌", "-"))):
        for pattern in _COMPILED_INDIA_ADMIN:
            for m in pattern.finditer(cleaned):
                m_str = m.group(0).strip()
                if m_str not in india_matches:
                    india_matches.append(m_str)
        for pattern in _COMPILED_INTL_ADMIN:
            for m in pattern.finditer(cleaned):
                m_str = m.group(0).strip()
                if m_str not in intl_matches:
                    intl_matches.append(m_str)
        if india_matches or intl_matches:
            return india_matches, intl_matches

    # 3. Check explicit creator location statements in free-form text
    for stmt_pattern in _CREATOR_LOCATION_STATEMENT_PATTERNS:
        for m in stmt_pattern.finditer(cleaned):
            captured = m.group(1).strip() if m.groups() else m.group(0).strip()
            cap_lower = captured.lower()
            if cap_lower == "indian":
                if "Indian Creator" not in india_matches:
                    india_matches.append("Indian Creator")
                continue
            elif cap_lower in ("american", "british", "canadian", "australian", "german", "japanese"):
                intl_label = f"{captured.title()} Creator"
                if intl_label not in intl_matches:
                    intl_matches.append(intl_label)
                continue

            # Evaluate captured location clause against place entities
            for pattern in _COMPILED_INDIA_ADMIN:
                for pm in pattern.finditer(captured):
                    p_str = pm.group(0).strip()
                    if p_str not in india_matches:
                        india_matches.append(p_str)

            for pattern in _COMPILED_INTL_ADMIN:
                for pm in pattern.finditer(captured):
                    p_str = pm.group(0).strip()
                    if p_str not in intl_matches:
                        intl_matches.append(p_str)

    return india_matches, intl_matches


def resolve_creator_target_folder(
    country: Optional[str] = None,
    channel_metadata: Optional[Any] = None,
    video_metadata: Optional[Any] = None,
    cohort_entry: Optional[Dict[str, Any]] = None,
    email: Optional[str] = None,
    contact_info: Optional[Any] = None,
    prospect_record: Optional[Any] = None,
    **kwargs,
) -> Tuple[str, CreatorTerritoryClassification]:
    """
    Deterministic creator territory classification and target Titan drafts folder resolver.

    Strict 8-Step Evidence Priority Hierarchy:
    1. Verified YouTube / channel country metadata (country == "IN" -> INDIA, country != "IN" -> INTERNATIONAL)
    2. Explicit creator / channel location (channel About / location fields)
    3. Creator-owned website or public social profile location
    4. Verified business / contact location
    5. Explicit creator-location statements from reliable public creator sources
    6. High-confidence operational cohort metadata (cohort territory tag)
    7. Email ccTLD as supporting evidence only (.in -> INDIA, .uk/.ca/.de -> INTERNATIONAL)
    8. UNKNOWN / Territory Review (default when evidence missing, inconclusive, or conflicting)

    Core Precision Rules:
    - Content geography MUST NOT equal creator location ("Indian village", "Desi food", India-related titles/tags/niche
      are topic geography and are NOT sufficient by themselves to classify as INDIA).
    - "Desi" alone is NEVER sufficient territory evidence.
    - Language/script (Devanagari, Hindi, Tamil) alone and appearance/accent remain strictly PROHIBITED signals.
    - Strong verified geographic evidence (Steps 1-5) always beats cohort (Step 6).
    - Cohort must NEVER override contradictory verified country/location evidence.
    - Email TLD must NEVER override explicit location evidence.
    - Conflicting strong evidence strictly produces UNKNOWN -> Drafts/Territory Review.
    """
    # -----------------------------------------------------------------------
    # 1. Verified YouTube / Channel Country Metadata
    # -----------------------------------------------------------------------
    resolved_country = country
    if not resolved_country and channel_metadata is not None:
        resolved_country = getattr(channel_metadata, "country", None)
        if isinstance(channel_metadata, dict) and not resolved_country:
            resolved_country = channel_metadata.get("country")

    if not resolved_country and video_metadata is not None:
        ch_meta = getattr(video_metadata, "channel_metadata", None)
        if ch_meta is not None:
            resolved_country = getattr(ch_meta, "country", None)
            if isinstance(ch_meta, dict) and not resolved_country:
                resolved_country = ch_meta.get("country")
        if not resolved_country and isinstance(video_metadata, dict):
            resolved_country = video_metadata.get("country") or video_metadata.get("channel_country")

    if not resolved_country and cohort_entry and isinstance(cohort_entry, dict):
        resolved_country = cohort_entry.get("channel_country") or cohort_entry.get("country")

    p1_country_code: Optional[str] = None
    p1_territory: Optional[str] = None
    if resolved_country and isinstance(resolved_country, str) and resolved_country.strip():
        code = resolved_country.strip().upper()
        if code == "IN":
            p1_country_code = "IN"
            p1_territory = TERRITORY_INDIA
        elif len(code) == 2 or code in ("USA", "GBR", "CAN", "AUS", "DEU", "JPN", "FRA", "KOR"):
            p1_country_code = code
            p1_territory = TERRITORY_INTERNATIONAL

    # -----------------------------------------------------------------------
    # 2. Explicit Creator / Channel Location (Channel About / Location Fields)
    # -----------------------------------------------------------------------
    about_text = ""
    about_location_field = ""
    if channel_metadata is not None:
        about_text = getattr(channel_metadata, "channel_description", "") or ""
        about_location_field = getattr(channel_metadata, "location", "") or ""
        if isinstance(channel_metadata, dict):
            about_text = about_text or channel_metadata.get("channel_description") or channel_metadata.get("about") or ""
            about_location_field = about_location_field or channel_metadata.get("location") or ""
    if not about_text and video_metadata is not None:
        ch_m = getattr(video_metadata, "channel_metadata", None)
        if ch_m is not None:
            about_text = getattr(ch_m, "channel_description", "") or ""
            about_location_field = getattr(ch_m, "location", "") or ""
            if isinstance(ch_m, dict):
                about_text = about_text or ch_m.get("channel_description") or ch_m.get("about") or ""
                about_location_field = about_location_field or ch_m.get("location") or ""
    if not about_text and cohort_entry and isinstance(cohort_entry, dict):
        about_text = cohort_entry.get("channel_description") or cohort_entry.get("about") or ""
        about_location_field = cohort_entry.get("location") or cohort_entry.get("channel_location") or ""

    p2_in_ev: List[str] = []
    p2_intl_ev: List[str] = []
    if about_location_field and isinstance(about_location_field, str):
        in_l, intl_l = _extract_creator_location_evidence(about_location_field, is_location_field=True)
        p2_in_ev.extend(in_l)
        p2_intl_ev.extend(intl_l)
    if about_text and isinstance(about_text, str) and about_text.strip():
        in_a, intl_a = _extract_creator_location_evidence(about_text, is_location_field=False)
        p2_in_ev.extend(in_a)
        p2_intl_ev.extend(intl_a)

    # Check for direct conflicts between Step 1 and Step 2
    if p1_territory == TERRITORY_INDIA and p2_intl_ev and not p2_in_ev:
        # Conflict: Verified country IN vs About location International
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_UNKNOWN,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="LOW",
            source="conflicting_geographic_evidence",
            evidence=[f"Channel country: {p1_country_code}", f"Contradictory About location: {', '.join(p2_intl_ev)}"],
            resolution_reason=f"Conflicting strong geographic evidence: channel country '{p1_country_code}' vs About location '{', '.join(p2_intl_ev)}'",
            country_code=None,
            details="Conflicting geographic evidence between channel country and About location",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf

    if p1_territory == TERRITORY_INTERNATIONAL and p2_in_ev and not p2_intl_ev:
        # Conflict: Verified country non-IN vs About location India
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_UNKNOWN,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="LOW",
            source="conflicting_geographic_evidence",
            evidence=[f"Channel country: {p1_country_code}", f"Contradictory About location: {', '.join(p2_in_ev)}"],
            resolution_reason=f"Conflicting strong geographic evidence: channel country '{p1_country_code}' vs About location '{', '.join(p2_in_ev)}'",
            country_code=None,
            details="Conflicting geographic evidence between channel country and About location",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # If Step 1 resolved and no conflict with Step 2, Step 1 wins
    if p1_territory == TERRITORY_INDIA:
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_INDIA,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="HIGH",
            source="channel_country",
            evidence=[f"Verified channel country code: {p1_country_code}"],
            resolution_reason=f"Explicit verified YouTube channel country metadata is '{p1_country_code}' (India)",
            country_code="IN",
            details=f"Verified channel country code '{p1_country_code}'",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf
    elif p1_territory == TERRITORY_INTERNATIONAL:
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_INTERNATIONAL,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="HIGH",
            source="channel_country",
            evidence=[f"Verified channel country code: {p1_country_code}"],
            resolution_reason=f"Explicit verified YouTube channel country metadata is '{p1_country_code}' (International)",
            country_code=p1_country_code,
            details=f"Verified non-Indian channel country code '{p1_country_code}'",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # If Step 1 was None, evaluate Step 2
    if p2_in_ev and not p2_intl_ev:
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_INDIA,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="HIGH",
            source="channel_about_location",
            evidence=p2_in_ev,
            resolution_reason=f"Creator-provided channel About mentions location: {', '.join(p2_in_ev)}",
            country_code="IN",
            details=f"Channel About location signals: {', '.join(p2_in_ev)}",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf
    elif p2_intl_ev and not p2_in_ev:
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_INTERNATIONAL,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="HIGH",
            source="channel_about_location",
            evidence=p2_intl_ev,
            resolution_reason=f"Creator-provided channel About mentions location: {', '.join(p2_intl_ev)}",
            country_code=None,
            details=f"Channel About location signals: {', '.join(p2_intl_ev)}",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf
    elif p2_in_ev and p2_intl_ev:
        clf = CreatorTerritoryClassification(
            territory=TERRITORY_UNKNOWN,
            target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
            confidence="LOW",
            source="conflicting_geographic_evidence",
            evidence=p2_in_ev + p2_intl_ev,
            resolution_reason=f"Contradictory location statements in channel About: {', '.join(p2_in_ev)} vs {', '.join(p2_intl_ev)}",
            country_code=None,
            details="Contradictory location statements in channel About",
        )
        return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # -----------------------------------------------------------------------
    # 3. Creator-Owned Website / Social Profile Location
    # -----------------------------------------------------------------------
    profile_snippets = []
    if contact_info is not None:
        if isinstance(contact_info, dict):
            profile_snippets.append(contact_info.get("raw_snippet") or "")
            profile_snippets.append(contact_info.get("evidence_reason") or "")
            profile_snippets.append(str(contact_info.get("alternate_routes") or ""))
        else:
            profile_snippets.append(getattr(contact_info, "raw_snippet", "") or "")
            profile_snippets.append(getattr(contact_info, "evidence_reason", "") or "")
    if prospect_record is not None and isinstance(prospect_record, dict):
        contact_dict = prospect_record.get("contact") or {}
        profile_snippets.append(contact_dict.get("raw_snippet") or "")
    if cohort_entry and isinstance(cohort_entry, dict):
        profile_snippets.append(cohort_entry.get("website") or "")
        profile_snippets.append(cohort_entry.get("social_link") or "")
        profile_snippets.append(cohort_entry.get("raw_snippet") or "")

    combined_profile_text = " ".join(s for s in profile_snippets if s)
    if combined_profile_text.strip():
        p3_in_ev, p3_intl_ev = _extract_creator_location_evidence(combined_profile_text)
        if p3_in_ev and not p3_intl_ev:
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INDIA,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="HIGH",
                source="creator_profile_location",
                evidence=p3_in_ev,
                resolution_reason=f"Creator website/social profile contains explicit location: {', '.join(p3_in_ev)}",
                country_code="IN",
                details=f"Creator profile location: {', '.join(p3_in_ev)}",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf
        elif p3_intl_ev and not p3_in_ev:
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INTERNATIONAL,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="HIGH",
                source="creator_profile_location",
                evidence=p3_intl_ev,
                resolution_reason=f"Creator website/social profile contains explicit location: {', '.join(p3_intl_ev)}",
                country_code=None,
                details=f"Creator profile location: {', '.join(p3_intl_ev)}",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # -----------------------------------------------------------------------
    # 4. Verified Business / Contact Location
    # -----------------------------------------------------------------------
    contact_loc_text = ""
    if contact_info is not None and isinstance(contact_info, dict):
        contact_loc_text = contact_info.get("raw_snippet", "") or ""
    if contact_loc_text:
        p4_in_ev, p4_intl_ev = _extract_creator_location_evidence(contact_loc_text, is_location_field=True)
        if p4_in_ev and not p4_intl_ev:
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INDIA,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="HIGH",
                source="business_contact_location",
                evidence=p4_in_ev,
                resolution_reason=f"Public business/contact location indicates India: {', '.join(p4_in_ev)}",
                country_code="IN",
                details=f"Business contact location: {', '.join(p4_in_ev)}",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf
        elif p4_intl_ev and not p4_in_ev:
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INTERNATIONAL,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="HIGH",
                source="business_contact_location",
                evidence=p4_intl_ev,
                resolution_reason=f"Public business/contact location indicates International: {', '.join(p4_intl_ev)}",
                country_code=None,
                details=f"Business contact location: {', '.join(p4_intl_ev)}",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # -----------------------------------------------------------------------
    # 5. Explicit Creator-Location Statements from Reliable Public Creator Sources
    # -----------------------------------------------------------------------
    statement_chunks = []
    if video_metadata is not None:
        v_desc = getattr(video_metadata, "description", "") or ""
        if isinstance(video_metadata, dict):
            v_desc = v_desc or video_metadata.get("description") or ""
        if v_desc:
            statement_chunks.append(v_desc)

    if cohort_entry and isinstance(cohort_entry, dict):
        c_desc = cohort_entry.get("description") or ""
        if c_desc:
            statement_chunks.append(c_desc)

    combined_statements = " ".join(s for s in statement_chunks if s)
    if combined_statements.strip():
        p5_in_ev, p5_intl_ev = _extract_creator_location_evidence(combined_statements, is_location_field=False)
        if p5_in_ev and not p5_intl_ev:
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INDIA,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="HIGH",
                source="creator_statement_location",
                evidence=p5_in_ev,
                resolution_reason=f"Explicit creator location statement in public description: {', '.join(p5_in_ev)}",
                country_code="IN",
                details=f"Creator statement location: {', '.join(p5_in_ev)}",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf
        elif p5_intl_ev and not p5_in_ev:
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INTERNATIONAL,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="HIGH",
                source="creator_statement_location",
                evidence=p5_intl_ev,
                resolution_reason=f"Explicit creator location statement in public description: {', '.join(p5_intl_ev)}",
                country_code=None,
                details=f"Creator statement location: {', '.join(p5_intl_ev)}",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # -----------------------------------------------------------------------
    # 6. High-Confidence Operational Cohort Metadata
    # -----------------------------------------------------------------------
    if cohort_entry and isinstance(cohort_entry, dict):
        c_territory = cohort_entry.get("territory")
        if c_territory and isinstance(c_territory, str) and c_territory.strip():
            t_clean = c_territory.strip().upper()
            if t_clean in ("IN", "INDIA", "INDIAN"):
                clf = CreatorTerritoryClassification(
                    territory=TERRITORY_INDIA,
                    target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                    confidence="HIGH",
                    source="cohort_metadata",
                    evidence=[f"Cohort territory tag: {c_territory}"],
                    resolution_reason=f"Explicit cohort territory tag is '{c_territory}'",
                    country_code="IN",
                    details=f"Cohort territory tag '{c_territory}'",
                )
                return COMMON_OUTREACH_DRAFT_FOLDER, clf
            elif t_clean in ("INTERNATIONAL", "INTL", "US", "USA", "UK", "GB", "GLOBAL"):
                clf = CreatorTerritoryClassification(
                    territory=TERRITORY_INTERNATIONAL,
                    target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                    confidence="HIGH",
                    source="cohort_metadata",
                    evidence=[f"Cohort territory tag: {c_territory}"],
                    resolution_reason=f"Explicit cohort territory tag is '{c_territory}'",
                    country_code=None,
                    details=f"Cohort territory tag '{c_territory}'",
                )
                return COMMON_OUTREACH_DRAFT_FOLDER, clf
            elif t_clean in ("UNKNOWN", "UNRESOLVED", "REVIEW"):
                clf = CreatorTerritoryClassification(
                    territory=TERRITORY_UNKNOWN,
                    target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                    confidence="LOW",
                    source="cohort_metadata",
                    evidence=[f"Cohort territory tag: {c_territory}"],
                    resolution_reason=f"Explicit cohort territory tag is '{c_territory}'",
                    country_code=None,
                    details=f"Cohort territory tag '{c_territory}'",
                )
                return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # -----------------------------------------------------------------------
    # 7. Email ccTLD as Supporting Evidence Only
    # -----------------------------------------------------------------------
    if email and isinstance(email, str) and email.strip():
        e_clean = email.strip().lower()
        if e_clean.endswith(".in") or e_clean.endswith(".co.in") or e_clean.endswith(".org.in") or e_clean.endswith(".gov.in"):
            domain = e_clean.split("@")[-1] if "@" in e_clean else e_clean
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INDIA,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="LOW",
                source="email_tld_support",
                evidence=[f"Supporting email domain: {domain}"],
                resolution_reason=f"Supporting email TLD '{domain}' in absence of contradictory metadata",
                country_code="IN",
                details=f"Supporting email TLD '{domain}'",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf
        elif any(e_clean.endswith(tld) for tld in (".uk", ".co.uk", ".ca", ".de", ".fr", ".au", ".jp", ".nz", ".nl", ".se", ".no", ".za")):
            domain = e_clean.split("@")[-1] if "@" in e_clean else e_clean
            clf = CreatorTerritoryClassification(
                territory=TERRITORY_INTERNATIONAL,
                target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
                confidence="LOW",
                source="email_tld_support",
                evidence=[f"Supporting international email domain: {domain}"],
                resolution_reason=f"Supporting international email TLD '{domain}' in absence of contradictory metadata",
                country_code=None,
                details=f"Supporting international email TLD '{domain}'",
            )
            return COMMON_OUTREACH_DRAFT_FOLDER, clf

    # -----------------------------------------------------------------------
    # 8. UNKNOWN / Default (Common Outreach Draft Destination)
    # -----------------------------------------------------------------------
    clf = CreatorTerritoryClassification(
        territory=TERRITORY_UNKNOWN,
        target_folder=COMMON_OUTREACH_DRAFT_FOLDER,
        confidence="LOW",
        source="unresolved_insufficient_evidence",
        evidence=[],
        resolution_reason="Insufficient verified geographic evidence; territory remains UNKNOWN",
        country_code=None,
        details="Insufficient verified geographic evidence; territory remains UNKNOWN",
    )
    return COMMON_OUTREACH_DRAFT_FOLDER, clf


GMAIL_DRAFTS_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
DEFAULT_TOKEN_PATH = Path(__file__).resolve().parent.parent / "data" / "credentials" / "gmail_token.json"


def refresh_gmail_access_token(token_file_path: Path = DEFAULT_TOKEN_PATH) -> Optional[str]:
    """
    Refreshes expired Gmail access_token using refresh_token and credentials.json.
    Returns the new access_token string if successful, else None.
    """
    try:
        if not token_file_path.exists():
            return None
        token_data = json.loads(token_file_path.read_text(encoding="utf-8"))
        refresh_token = token_data.get("refresh_token")
        if not refresh_token:
            return None

        cred_file = token_file_path.parent / "credentials.json"
        client_id = None
        client_secret = None
        if cred_file.exists():
            cred_data = json.loads(cred_file.read_text(encoding="utf-8"))
            installed = cred_data.get("installed", cred_data.get("web", {}))
            client_id = installed.get("client_id")
            client_secret = installed.get("client_secret")

        if not client_id or not client_secret:
            return None

        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=10,
        )
        if resp.status_code == 200:
            new_data = resp.json()
            new_access_token = new_data.get("access_token")
            if new_access_token:
                token_data["access_token"] = new_access_token
                token_file_path.write_text(json.dumps(token_data, indent=2), encoding="utf-8")
                logger.info("[EMAIL_DRAFTER] Successfully refreshed Gmail OAuth access_token.")
                return new_access_token
    except Exception as exc:
        logger.warning(f"[EMAIL_DRAFTER] Automatic token refresh attempt failed: {exc}")
    return None


import email
import email.utils
import hashlib


from email.header import decode_header


def decode_mime_header(header_val: Optional[str]) -> str:
    """
    Decode MIME-encoded header string (e.g. =?utf-8?q?...=) into clean unicode string.
    """
    if not header_val:
        return ""
    decoded_fragments = []
    for frag, enc in decode_header(header_val):
        if isinstance(frag, bytes):
            charset = enc or "utf-8"
            try:
                decoded_fragments.append(frag.decode(charset, errors="ignore"))
            except Exception:
                decoded_fragments.append(frag.decode("utf-8", errors="ignore"))
        else:
            decoded_fragments.append(str(frag))
    return "".join(decoded_fragments).strip()


def parse_mime_body_and_attachments(raw_bytes: bytes) -> Tuple[str, str, str, int]:
    """
    Parse RFC822 raw MIME bytes and return (subject, plain_text_body, html_body, attachment_count).
    """
    msg = email.message_from_bytes(raw_bytes)
    subject = decode_mime_header(msg.get("Subject", ""))
    plain_body = ""
    html_body = ""
    attachment_count = 0

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if "attachment" in disp:
                attachment_count += 1
                continue

            payload = part.get_payload(decode=True)
            if payload is None:
                continue

            charset = part.get_content_charset() or "utf-8"
            text_str = payload.decode(charset, errors="ignore")

            if content_type == "text/plain":
                plain_body += text_str
            elif content_type == "text/html":
                html_body += text_str
    else:
        content_type = msg.get_content_type()
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            text_str = payload.decode(charset, errors="ignore")
            if content_type == "text/plain":
                plain_body = text_str
            elif content_type == "text/html":
                html_body = text_str

    return subject.strip(), plain_body.strip(), html_body.strip(), attachment_count


def generate_deterministic_message_id(
    run_id: Optional[str],
    video_id: str,
    domain: str = "aithumbnailstudio.in",
) -> str:
    """
    Generate an RFC 5322 deterministic Message-ID correlated to run_id and video_id.
    Prevents duplicate drafts across runs or during retries.
    """
    clean_vid = re.sub(r"[^a-zA-Z0-9_\-]", "", str(video_id).strip()) or "vid"
    clean_run = re.sub(r"[^a-zA-Z0-9_\-]", "", str(run_id or "").strip())
    if not clean_run:
        clean_run = f"run-{datetime.now(timezone.utc).strftime('%Y%m%d')}"
    clean_domain = str(domain).strip().lstrip("@") or "aithumbnailstudio.in"
    return f"<tai-{clean_run}-{clean_vid}@{clean_domain}>"


def discover_drafts_mailbox(
    mail: imaplib.IMAP4_SSL,
    preferred_folder: Optional[str] = None,
) -> str:
    """
    Dynamically discover the authentic Drafts mailbox from the authenticated Titan IMAP server.
    Safely inspects LIST response attributes for \\Drafts, falling back to canonical names.
    Never exposes passwords or sensitive information.
    """
    if preferred_folder and preferred_folder.strip():
        clean_pref = preferred_folder.strip().strip('"')
        if clean_pref.lower() not in ("drafts", "inbox.drafts", ""):
            # Explicit non-standard folder requested by caller/user
            return clean_pref
        try:
            sel_res = mail.select(f'"{clean_pref}"')
            if isinstance(sel_res, (tuple, list)) and len(sel_res) > 0 and sel_res[0] == "OK":
                logger.info(f"[TitanDraft] Draft mailbox: {clean_pref}")
                return clean_pref
        except Exception:
            pass

    try:
        status, folders = mail.list()
        if status == "OK" and folders:
            # 1. Search for folder with \Drafts attribute
            for f in folders:
                decoded = f.decode("utf-8", errors="ignore") if isinstance(f, bytes) else str(f)
                if r"\Drafts" in decoded or r"\drafts" in decoded.lower():
                    parts = re.split(r'\s+"[/\\]"\s+', decoded, maxsplit=1)
                    if len(parts) == 2:
                        folder_name = parts[1].strip().strip('"')
                        logger.info(f"[TitanDraft] Draft mailbox: {folder_name}")
                        return folder_name

            # 2. Search for common standard names case-insensitively
            for f in folders:
                decoded = f.decode("utf-8", errors="ignore") if isinstance(f, bytes) else str(f)
                parts = re.split(r'\s+"[/\\]"\s+', decoded, maxsplit=1)
                if len(parts) == 2:
                    folder_name = parts[1].strip().strip('"')
                    if folder_name.lower() in ("drafts", "inbox.drafts", "[gmail]/drafts", "[other]/drafts"):
                        logger.info(f"[TitanDraft] Draft mailbox: {folder_name}")
                        return folder_name
    except Exception as exc:
        logger.warning(f"[EMAIL_DRAFTER][TITAN] Mailbox discovery note: {exc}")

    fallback = TITAN_DRAFTS_FOLDER or "Drafts"
    logger.info(f"[TitanDraft] Draft mailbox: {fallback}")
    return fallback


MAX_MIME_PAYLOAD_BYTES = 2_000_000
SAFE_MIME_PAYLOAD_TARGET_BYTES = 1_850_000
INLINE_PASSTHROUGH_MIME_THRESHOLD_BYTES = 1_500_000


def _estimate_base64_part_bytes(raw_bytes_len: int) -> int:
    """Estimate RFC 2045 base64 encoded payload + line breaks + MIME part header bytes."""
    b64_len = ((max(0, int(raw_bytes_len)) + 2) // 3) * 4
    crlf_lines = (b64_len // 76) + 2
    return b64_len + (crlf_lines * 2) + 320


def _transcode_image_bytes_in_memory(
    raw_bytes: bytes,
    quality: int = 85,
    scale: float = 1.0,
) -> Optional[bytes]:
    """
    Re-encode raw image bytes into in-memory RGB JPEG without modifying disk files.
    Returns None if ``raw_bytes`` is not a decodable raster image (e.g., synthetic dummy test bytes).
    """
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as img:
            target = img
            if scale < 0.999:
                new_w = max(320, int(round(img.width * scale)))
                new_h = max(180, int(round(img.height * scale)))
                resampling = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)
                target = img.resize((new_w, new_h), resampling)
            if target.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", target.size, (255, 255, 255))
                if target.mode == "P":
                    target = target.convert("RGBA")
                alpha = target.split()[-1] if target.mode in ("RGBA", "LA") else None
                bg.paste(target.convert("RGB"), mask=alpha)
                rgb = bg
            elif target.mode != "RGB":
                rgb = target.convert("RGB")
            else:
                rgb = target
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=int(quality), optimize=True)
            return buf.getvalue()
    except Exception:
        return None


def _build_mime_image_part(
    payload_bytes: bytes,
    subtype: str,
    filename: str,
    content_id: str,
) -> MIMEImage:
    """Create a MIMEImage attachment with consistent Content-Disposition and Content-ID headers."""
    mime_img = MIMEImage(payload_bytes, _subtype=subtype)
    mime_img.add_header("Content-Disposition", "attachment", filename=filename)
    mime_img.add_header("Content-ID", content_id)
    return mime_img


def _prepare_mime_attachment_parts(
    msg_template: MIMEMultipart,
    video_id: str,
    attachment_specs: List[Tuple[str, Optional[Path], str, str]],
) -> Tuple[List[Tuple[str, MIMEImage]], int, int]:
    """
    Build attachment ``MIMEImage`` parts while keeping total encoded MIME payload
    strictly below ``MAX_MIME_PAYLOAD_BYTES`` (< 2.0 MB) for decodable images without
    altering local source PNG files on disk.
    """
    base_overhead = len(msg_template.as_bytes()) + 512
    loaded: List[Tuple[str, Path, bytes, str, str]] = []
    for key, path_obj, base_stem, cid in attachment_specs:
        if path_obj and path_obj.exists() and path_obj.is_file():
            loaded.append((key, path_obj, path_obj.read_bytes(), base_stem, cid))

    if not loaded:
        return [], 0, base_overhead

    raw_total_est = base_overhead + sum(_estimate_base64_part_bytes(len(item[2])) for item in loaded)
    if raw_total_est <= INLINE_PASSTHROUGH_MIME_THRESHOLD_BYTES:
        parts = [
            (
                key,
                _build_mime_image_part(raw_bytes, "png", f"{video_id}_{base_stem}.png", cid),
            )
            for key, _p, raw_bytes, base_stem, cid in loaded
        ]
        return parts, raw_total_est, raw_total_est

    # Pass 1+: keep original dimensions (1280x720) with progressive JPEG quality first;
    # fall back to modest downscaling only if extreme entropy prevents hitting budget.
    compression_ladder: Tuple[Tuple[float, int], ...] = (
        (1.0, 86),
        (1.0, 78),
        (1.0, 68),
        (1.0, 58),
        (0.85, 72),
        (0.72, 62),
        (0.58, 52),
    )

    chosen: Optional[List[Tuple[str, MIMEImage]]] = None
    best_est = raw_total_est

    for scale, quality in compression_ladder:
        cand_items: List[Tuple[str, bytes, str, str, str]] = []
        est = base_overhead
        for key, _p, raw_bytes, base_stem, cid in loaded:
            encoded = _transcode_image_bytes_in_memory(raw_bytes, quality=quality, scale=scale)
            if encoded is not None:
                cand_bytes = encoded
                subtype = "jpeg"
                ext = "jpg"
            else:
                cand_bytes = raw_bytes
                subtype = "png"
                ext = "png"
            est += _estimate_base64_part_bytes(len(cand_bytes))
            cand_items.append((key, cand_bytes, subtype, f"{video_id}_{base_stem}.{ext}", cid))

        if est < best_est:
            best_est = est
            chosen = [
                (key, _build_mime_image_part(c_bytes, subtype, fname, cid))
                for key, c_bytes, subtype, fname, cid in cand_items
            ]
        if est <= SAFE_MIME_PAYLOAD_TARGET_BYTES:
            break

    if chosen is None:
        chosen = [
            (key, _build_mime_image_part(raw_bytes, "png", f"{video_id}_{base_stem}.png", cid))
            for key, _p, raw_bytes, base_stem, cid in loaded
        ]

    return chosen, raw_total_est, best_est


def build_mime_message(
    msg_result: PersonalizedMessageResult,
    run_id: Optional[str] = None,
    message_id: Optional[str] = None,
    from_email: Optional[str] = None,
) -> Tuple[MIMEMultipart, bool, bool, bool]:
    """
    Construct a standards-compliant HTML/MIME multipart email message from a PersonalizedMessageResult.

    Structure:
    multipart/mixed
    ├── multipart/alternative
    │   ├── text/plain (utf-8)
    │   └── text/html (utf-8)
    ├── attachment 1 (image/png)
    ├── attachment 2 (image/png)
    └── attachment 3 (image/png)

    Returns:
        Tuple of (MIMEMultipart message, orig_attached: bool, ba_attached: bool, yt_attached: bool).
    """
    recipient = msg_result.email.strip() if msg_result.email else ""
    subject = msg_result.subject_line.strip() if msg_result.subject_line else ""
    raw_body = msg_result.message_body.strip() if msg_result.message_body else ""

    if not recipient:
        raise ValueError("Recipient email address in PersonalizedMessageResult must not be empty")
    if not subject:
        raise ValueError("Subject line in PersonalizedMessageResult must not be empty")
    if not raw_body:
        raise ValueError("Message body in PersonalizedMessageResult must not be empty (EMAIL_BODY_EMPTY_BEFORE_MIME)")

    msg = MIMEMultipart("mixed")
    if from_email and from_email.strip():
        msg["From"] = from_email.strip()
    msg["To"] = recipient
    msg["Subject"] = Header(subject, "utf-8")
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["MIME-Version"] = "1.0"

    # Deterministic RFC 5322 Message-ID
    if message_id and message_id.strip():
        msg["Message-ID"] = message_id.strip()
    else:
        domain = (from_email.split("@")[-1] if from_email and "@" in from_email else None) or "aithumbnailstudio.in"
        msg["Message-ID"] = generate_deterministic_message_id(run_id=run_id, video_id=msg_result.video_id, domain=domain)

    # Prepare plain text body with canonical signature guaranteed
    plain_body = normalize_and_append_signature(raw_body)
    if not plain_body or not plain_body.strip():
        raise ValueError("Normalized plain_body is empty after signature processing")

    # Convert paragraphs to HTML
    html_paragraphs = []
    for p in plain_body.split("\n\n"):
        p_clean = p.strip()
        if not p_clean:
            continue
        p_html = p_clean.replace("\n", "<br>")
        # Render aithumbnailstudio.in and https://aithumbnailstudio.in as active web links
        def _replace_website_url(m: re.Match) -> str:
            val = m.group(0)
            if val.startswith("http"):
                return f'<a href="{val}" target="_blank" rel="noopener noreferrer" style="color:#0066cc;text-decoration:none;font-weight:500;">{val}</a>'
            return f'<a href="https://{val}" target="_blank" rel="noopener noreferrer" style="color:#0066cc;text-decoration:none;font-weight:500;">{val}</a>'

        p_html = re.sub(r'(?<!@)\b(?:https?://)?aithumbnailstudio\.in\b', _replace_website_url, p_html)
        html_paragraphs.append(f"<p>{p_html}</p>")

    html_body = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #222222; line-height: 1.6; max-width: 680px; margin: 0 auto; padding: 20px; }}
p {{ margin-bottom: 16px; }}
a {{ color: #0066cc; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
{"".join(html_paragraphs)}
</body>
</html>"""

    # Alternative container for plain text vs HTML body (Direct child of multipart/mixed)
    alt_part = MIMEMultipart("alternative")
    text_part = MIMEText(plain_body, "plain", "utf-8")
    text_part.add_header("Content-Transfer-Encoding", "quoted-printable")
    html_part = MIMEText(html_body, "html", "utf-8")
    html_part.add_header("Content-Transfer-Encoding", "quoted-printable")

    alt_part.attach(text_part)
    alt_part.attach(html_part)
    msg.attach(alt_part)

    gen_attached = False
    ba_attached = False
    yt_attached = False

    gen_path_str = msg_result.generated_thumbnail_image_path
    if not gen_path_str:
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = Path(f"data/generated_thumbnails/{msg_result.video_id}{ext}")
            if cand.exists() and cand.is_file():
                gen_path_str = str(cand.resolve())
                break

    ba_path_str = msg_result.before_after_image_path
    if not ba_path_str:
        cand = Path(f"data/qa/{msg_result.video_id}/{msg_result.video_id}_before_after.png")
        if cand.exists() and cand.is_file():
            ba_path_str = str(cand.resolve())

    yt_path_str = msg_result.youtube_mockup_image_path
    if not yt_path_str:
        cand = Path(f"data/qa/{msg_result.video_id}/{msg_result.video_id}_youtube_mockup.png")
        if cand.exists() and cand.is_file():
            yt_path_str = str(cand.resolve())

    attachment_specs: List[Tuple[str, Optional[Path], str, str]] = [
        ("gen", Path(gen_path_str) if gen_path_str else None, "redesign", "<generated_thumbnail>"),
        ("ba", Path(ba_path_str) if ba_path_str else None, "before_after", "<before_after>"),
        ("yt", Path(yt_path_str) if yt_path_str else None, "youtube_mockup", "<youtube_mockup>"),
    ]

    prepared_parts, raw_est_bytes, opt_est_bytes = _prepare_mime_attachment_parts(
        msg_template=msg,
        video_id=msg_result.video_id,
        attachment_specs=attachment_specs,
    )
    attached_map: Dict[str, bool] = {}
    for key, mime_img in prepared_parts:
        msg.attach(mime_img)
        attached_map[key] = True

    gen_attached = bool(attached_map.get("gen", False))
    ba_attached = bool(attached_map.get("ba", False))
    yt_attached = bool(attached_map.get("yt", False))

    if raw_est_bytes > opt_est_bytes:
        actual_mime_bytes = len(msg.as_bytes())
        logger.info(
            f"[EMAIL_DRAFTER] Optimized MIME payload for {msg_result.video_id}: "
            f"raw_est={raw_est_bytes}B -> actual_mime={actual_mime_bytes}B "
            f"(budget<{MAX_MIME_PAYLOAD_BYTES}B, attachments={len(prepared_parts)})"
        )

    return msg, gen_attached, ba_attached, yt_attached


# ---------------------------------------------------------------------------
# Phase N.10.8 — Provider Abstraction Architecture
# ---------------------------------------------------------------------------

class EmailDraftProvider(ABC):
    """Abstract base interface for draft providers (Titan IMAP vs Gmail REST)."""

    @abstractmethod
    def create_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Path | str = DEFAULT_QA_DIR,
        **kwargs,
    ) -> EmailDraftResult:
        """Constructs/validates email draft and returns structured EmailDraftResult."""
        pass


class GmailRestDraftProvider(EmailDraftProvider):
    """Gmail REST API draft provider implementation."""

    def create_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Path | str = DEFAULT_QA_DIR,
        access_token: Optional[str] = None,
        credentials_path: Optional[Union[str, Path]] = None,
        timeout: int = 15,
        **kwargs,
    ) -> EmailDraftResult:
        from modules.generation_canary_policy import enforce_canary_boundary
        _vid_hint = getattr(getattr(input_data, "personalized_message_result", None) or input_data, "video_id", None)
        enforce_canary_boundary(
            "email_drafting",
            mode=kwargs.get("execution_mode") or kwargs.get("mode"),
            canary_mode=kwargs.get("canary_mode"),
            run_id=kwargs.get("run_id"),
            video_id=_vid_hint,
            details={"method": "GmailRestDraftProvider.create_draft"},
        )
        # 1. Extract and validate PersonalizedMessageResult
        if isinstance(input_data, EmailDraftInput):
            msg_result = getattr(input_data, "personalized_message_result", None) or getattr(input_data, "message_result", None)
        elif isinstance(input_data, PersonalizedMessageResult):
            msg_result = input_data
        else:
            raise ValueError(f"Invalid input_data type for GmailRestDraftProvider: {type(input_data)}")

        if msg_result is None:
            raise ValueError("PersonalizedMessageResult input to GmailRestDraftProvider must not be None")

        if hasattr(msg_result, "status"):
            if msg_result.status == "ERROR":
                raise ValueError("Cannot create email draft for a failed PersonalizedMessageResult (status='ERROR')")
        else:
            raise ValueError(f"Invalid input_data type for GmailRestDraftProvider: {type(input_data)}")

        vid = msg_result.video_id
        recipient = msg_result.email.strip() if msg_result.email else ""
        subject = msg_result.subject_line.strip() if msg_result.subject_line else ""

        if not vid or not vid.strip():
            raise ValueError("video_id in PersonalizedMessageResult must not be empty")
        if not recipient:
            raise ValueError("Recipient email address in PersonalizedMessageResult must not be empty")
        if not subject:
            raise ValueError("Subject line in PersonalizedMessageResult must not be empty")
        if not msg_result.message_body or not msg_result.message_body.strip():
            raise ValueError("Message body in PersonalizedMessageResult must not be empty")

        created_at_iso = datetime.now(timezone.utc).isoformat()
        qa_dir = resolve_runtime_qa_dir(qa_dir)

        # 2. Build MIME email message
        mime_msg, gen_attached, ba_attached, yt_attached = build_mime_message(msg_result)
        raw_b64 = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("ascii")

        # Determine overall status based on requested vs attached artifacts
        has_req_gen = bool(msg_result.generated_thumbnail_image_path)
        has_req_ba = bool(msg_result.before_after_image_path)
        has_req_yt = bool(msg_result.youtube_mockup_image_path)
        
        missing_artifact = (has_req_gen and not gen_attached) or (has_req_ba and not ba_attached) or (has_req_yt and not yt_attached)
        final_status = "PARTIAL" if missing_artifact else "SUCCESS"

        # 3. Duplicate Draft Protection Check (Cached Artifact Reuse)
        if not force_refresh and mock_draft_id is None:
            existing_draft_file = Path(qa_dir) / vid / "email_draft_result.json"
            if existing_draft_file.exists() and existing_draft_file.is_file():
                try:
                    cached_data = json.loads(existing_draft_file.read_text(encoding="utf-8"))
                    cached_res = EmailDraftResult(**cached_data)
                    if (
                        cached_res.video_id == vid
                        and cached_res.recipient_email == recipient
                        and cached_res.status in ("SUCCESS", "PARTIAL")
                        and cached_res.draft_id
                        and cached_res.generated_thumbnail_attached == gen_attached
                        and cached_res.before_after_attached == ba_attached
                        and cached_res.youtube_mockup_attached == yt_attached
                    ):
                        logger.info(
                            f"[EMAIL_DRAFTER] Reusing valid existing Gmail draft ID='{cached_res.draft_id}' for video_id={vid}. Skipping duplicate API call."
                        )
                        return cached_res
                except Exception as exc:
                    logger.warning(f"[EMAIL_DRAFTER] Could not parse existing draft artifact ({existing_draft_file}): {exc}")

        # 4. Handle Mock Draft Mode (strictly isolated to offline unit tests)
        if mock_draft_id is not None:
            raw_env = (os.getenv("ENVIRONMENT") or os.getenv("TAI_ENV") or "production").strip().lower()
            is_production = raw_env not in ("test", "development", "dev")
            if is_production:
                logger.critical(
                    f"[EMAIL_DRAFTER] [CRITICAL_SAFETY_VIOLATION] mock_draft_id supplied in production mode for Gmail draft! Strictly blocked."
                )
                raise RuntimeError("mock_draft_id is strictly prohibited in production mode!")
            logger.info(f"[EMAIL_DRAFTER] Created mock Gmail draft ID='{mock_draft_id}' for video_id={vid}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=mock_draft_id,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 5. Resolve OAuth Access Token
        token_file = Path(credentials_path) if credentials_path else DEFAULT_TOKEN_PATH
        token = access_token or os.environ.get("GMAIL_ACCESS_TOKEN")
        if not token:
            if token_file.exists() and token_file.is_file():
                try:
                    token_data = json.loads(token_file.read_text(encoding="utf-8"))
                    token = token_data.get("access_token")
                except Exception as exc:
                    logger.warning(f"[EMAIL_DRAFTER] Could not read token file ({token_file}): {exc}")

        if not token:
            logger.warning(f"[EMAIL_DRAFTER] Gmail OAuth access token unavailable for video_id={vid}. Draft creation failed.")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message="Gmail authentication access token unavailable",
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 6. Execute Gmail REST API Draft Creation
        payload = {
            "message": {
                "raw": raw_b64
            }
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        try:
            logger.info(f"[EMAIL_DRAFTER] Calling Gmail API (drafts.create) for recipient={recipient}...")
            resp = requests.post(GMAIL_DRAFTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)
            if resp.status_code == 401:
                logger.warning(f"[EMAIL_DRAFTER] Received 401 Unauthorized for video_id={vid}. Attempting automatic OAuth token refresh...")
                refreshed_token = refresh_gmail_access_token(token_file)
                if refreshed_token:
                    headers["Authorization"] = f"Bearer {refreshed_token}"
                    resp = requests.post(GMAIL_DRAFTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

            resp.raise_for_status()

            resp_data = resp.json()
            draft_id = resp_data.get("id")

            if not draft_id:
                logger.error(f"[EMAIL_DRAFTER] Gmail API returned response without draft id: {resp_data}")
                res = EmailDraftResult(
                    video_id=vid,
                    recipient_email=recipient,
                    subject_line=subject,
                    status="FAILURE",
                    draft_id=None,
                    generated_thumbnail_attached=gen_attached,
                    original_thumbnail_attached=False,
                    before_after_attached=ba_attached,
                    youtube_mockup_attached=yt_attached,
                    created_at=created_at_iso,
                    error_message="Gmail API response missing draft id",
                )
                save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                return res

            logger.info(f"[EMAIL_DRAFTER] Successfully created Gmail draft ID='{draft_id}' for video_id={vid}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=draft_id,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        except Exception as exc:
            logger.error(f"[EMAIL_DRAFTER] Failed to create Gmail draft for video_id={vid}: {exc}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message=str(exc),
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res


def check_existing_titan_draft(
    mail: imaplib.IMAP4_SSL,
    drafts_folder: str,
    subject: str,
    recipient: str,
    video_id: str,
    message_id: Optional[str] = None,
    known_message_id: Optional[str] = None,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    Safely check if a matching draft already exists in the specified target Titan Drafts folder.
    Searches recent draft messages and matches deterministic Message-ID, video_id, or subject.
    Returns (draft_uid_or_num, metrics) if found and verified, else None.
    """
    known_id = (known_message_id or "").strip()
    # A local result is only a hint. Use a valid RFC Message-ID as a quoted IMAP search term.
    if not re.fullmatch(r'<[!-~]+>', known_id) or any(char in known_id for char in '"\\'):
        known_id = ""
    try:
        clean_folder = drafts_folder.strip().strip('"')
        quoted_folder = f'"{clean_folder}"'

        sel_status = "NO"
        try:
            res = mail.select(quoted_folder)
            sel_status = res[0] if isinstance(res, (tuple, list)) and len(res) > 0 else "OK"
        except Exception:
            if " " not in clean_folder:
                try:
                    res = mail.select(clean_folder)
                    sel_status = res[0] if isinstance(res, (tuple, list)) and len(res) > 0 else "OK"
                except Exception:
                    sel_status = "NO"

        if sel_status != "OK":
            if known_id:
                raise imaplib.IMAP4.error(f"Could not verify known draft in '{clean_folder}'")
            return None

        known_uids = []
        if known_id:
            search_status, search_data = mail.uid("SEARCH", None, "HEADER", "Message-ID", f'"{known_id}"')
            if search_status != "OK" or not search_data or not isinstance(search_data[0], bytes):
                raise imaplib.IMAP4.error(f"Could not search for known draft in '{clean_folder}'")
            known_uids = search_data[0].split()

        uids = []
        is_uid_mode = True
        try:
            search_res = mail.uid("SEARCH", None, "ALL")
            if isinstance(search_res, (tuple, list)) and len(search_res) >= 2 and search_res[0] == "OK":
                msg_uids = search_res[1]
                if msg_uids and msg_uids[0]:
                    uids = msg_uids[0].split() if isinstance(msg_uids[0], bytes) else str(msg_uids[0]).encode("ascii").split()
        except Exception:
            pass

        if not uids:
            try:
                search_res = mail.search(None, "ALL")
                if isinstance(search_res, (tuple, list)) and len(search_res) >= 2 and search_res[0] == "OK":
                    msg_uids = search_res[1]
                    if msg_uids and msg_uids[0]:
                        uids = msg_uids[0].split() if isinstance(msg_uids[0], bytes) else str(msg_uids[0]).encode("ascii").split()
                        is_uid_mode = False
            except Exception:
                pass

        targets = [(uid, True) for uid in reversed(known_uids)]
        targets.extend((uid, is_uid_mode) for uid in reversed(uids[-25:]) if not is_uid_mode or uid not in known_uids)
        for target_uid, use_uid in targets:
            uid_str = target_uid.decode("ascii", errors="ignore") if isinstance(target_uid, bytes) else str(target_uid)
            fetch_res = None
            if use_uid:
                try:
                    fetch_res = mail.uid("FETCH", uid_str, "(FLAGS BODY.PEEK[HEADER])")
                except Exception:
                    pass
            is_known_uid = use_uid and target_uid in known_uids
            if not is_known_uid and (
                not isinstance(fetch_res, (tuple, list)) or len(fetch_res) < 2 or fetch_res[0] != "OK"
            ):
                try:
                    fetch_res = mail.fetch(uid_str, "(FLAGS BODY.PEEK[HEADER])")
                except Exception:
                    pass
                if not fetch_res or not isinstance(fetch_res, (tuple, list)) or len(fetch_res) < 2 or fetch_res[0] != "OK":
                    try:
                        fetch_res = mail.fetch(uid_str, "(FLAGS RFC822)")
                    except Exception:
                        pass

            if not isinstance(fetch_res, (tuple, list)) or len(fetch_res) < 2:
                if is_known_uid:
                    raise imaplib.IMAP4.error(f"Could not fetch known draft UID {uid_str}")
                continue
            fetch_status, fetch_data = fetch_res[0], fetch_res[1]
            if fetch_status != "OK" or not fetch_data or not fetch_data[0]:
                if is_known_uid:
                    raise imaplib.IMAP4.error(f"Could not fetch known draft UID {uid_str}")
                continue

            raw_header_bytes = None
            flags_str = ""
            for item in fetch_data:
                if isinstance(item, tuple):
                    if len(item) > 0 and isinstance(item[0], bytes):
                        flags_str += item[0].decode("ascii", errors="ignore")
                    if len(item) > 1 and isinstance(item[1], bytes):
                        raw_header_bytes = item[1]
                elif isinstance(item, bytes):
                    flags_str += item.decode("ascii", errors="ignore")

            if not raw_header_bytes:
                if is_known_uid:
                    raise imaplib.IMAP4.error(f"Could not read known draft UID {uid_str}")
                continue
            if re.search(r"\\Deleted\b", flags_str, re.IGNORECASE):
                continue

            msg_obj = email.message_from_bytes(raw_header_bytes)
            f_mid = decode_mime_header(msg_obj.get("Message-ID", "")).strip()
            f_subj = decode_mime_header(msg_obj.get("Subject", "")).strip()
            f_to = decode_mime_header(msg_obj.get("To", "")).strip()

            clean_mid = message_id.strip("<> \r\n\t").lower() if message_id else ""
            clean_f_mid = f_mid.strip("<> \r\n\t").lower() if f_mid else ""
            clean_rec = recipient.strip().lower() if recipient else ""
            clean_to = f_to.strip().lower() if f_to else ""
            clean_vid = video_id.strip().lower() if video_id else ""

            rec_match = bool(clean_rec and clean_to and (clean_rec in clean_to or clean_to in clean_rec))
            mid_match = bool(clean_mid and clean_f_mid and (clean_mid == clean_f_mid or clean_mid in clean_f_mid or clean_f_mid in clean_mid))
            vid_match = bool(clean_vid and (clean_vid in clean_f_mid or clean_vid in f_subj.lower()))

            # Deterministic draft matching: A draft belongs to this video/recipient IF AND ONLY IF:
            # 1. Exact Message-ID matches (and recipient matches if present), OR
            # 2. Video ID matches in Message-ID/subject AND recipient matches.
            # Loose subject matching is strictly forbidden as all outreach drafts share the canonical subject line.
            known_match = (
                is_known_uid and f_mid.lower() == known_id.lower()
                and email.utils.parseaddr(f_to)[1].lower() == clean_rec
            )
            recent_match = (mid_match and (rec_match or not clean_to)) or (vid_match and rec_match)
            if known_match or (not is_known_uid and recent_match):
                metrics = {
                    "video_id": video_id,
                    "target_folder": clean_folder,
                    "draft_uid": uid_str,
                    "message_id": f_mid or message_id,
                    "fetched_subject": f_subj,
                    "fetched_to": f_to,
                    "flags": flags_str,
                    "verification_passed": True,
                }
                return uid_str, metrics
    except Exception as exc:
        if known_id:
            raise
        logger.warning(f"[EMAIL_DRAFTER][TITAN] Existing draft search exception: {exc}")
    return None


def verify_titan_draft_post_append(
    mail: imaplib.IMAP4_SSL,
    drafts_folder: str,
    subject: str,
    video_id: str,
    recipient: Optional[str] = None,
    from_email: Optional[str] = None,
    message_id: Optional[str] = None,
    expected_uid: Optional[str] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Select target drafts folder, fetch the appended draft from Titan IMAP by expected UID
    or Message-ID, parse its headers and structure, and verify target folder, \\Draft flag,
    From address, To recipient, and Message-ID.
    """
    try:
        clean_folder = drafts_folder.strip().strip('"')
        quoted_folder = f'"{clean_folder}"'

        sel_status = "NO"
        try:
            res = mail.select(quoted_folder)
            sel_status = res[0] if isinstance(res, (tuple, list)) and len(res) > 0 else "OK"
        except Exception:
            if " " not in clean_folder:
                try:
                    res = mail.select(clean_folder)
                    sel_status = res[0] if isinstance(res, (tuple, list)) and len(res) > 0 else "OK"
                except Exception:
                    sel_status = "NO"

        if sel_status != "OK":
            return False, f"Could not select target drafts folder '{drafts_folder}'", {}

        target_uid = expected_uid
        target_raw_bytes = None
        target_flags_str = ""
        target_subj = ""
        target_plain = ""
        target_html = ""
        target_to = ""
        target_from = ""
        target_mid = ""
        target_attachments = 0

        # Step 1: If expected_uid is known from APPEND response, fetch it directly
        if target_uid:
            try:
                fetch_res = mail.uid("FETCH", str(target_uid), "(FLAGS RFC822)")
                if isinstance(fetch_res, (tuple, list)) and len(fetch_res) >= 2 and fetch_res[0] == "OK":
                    fetch_data = fetch_res[1]
                    if fetch_data and fetch_data[0]:
                        for item in fetch_data:
                            if isinstance(item, tuple):
                                if len(item) > 0 and isinstance(item[0], bytes):
                                    target_flags_str += item[0].decode("ascii", errors="ignore")
                                if len(item) > 1 and isinstance(item[1], bytes):
                                    target_raw_bytes = item[1]
                            elif isinstance(item, bytes):
                                target_flags_str += item.decode("ascii", errors="ignore")
            except Exception:
                pass

            if not target_raw_bytes:
                try:
                    fetch_res = mail.fetch(str(target_uid), "(FLAGS RFC822)")
                    if isinstance(fetch_res, (tuple, list)) and len(fetch_res) >= 2 and fetch_res[0] == "OK":
                        fetch_data = fetch_res[1]
                        if fetch_data and fetch_data[0]:
                            for item in fetch_data:
                                if isinstance(item, tuple):
                                    if len(item) > 0 and isinstance(item[0], bytes):
                                        target_flags_str += item[0].decode("ascii", errors="ignore")
                                    if len(item) > 1 and isinstance(item[1], bytes):
                                        target_raw_bytes = item[1]
                                elif isinstance(item, bytes):
                                    target_flags_str += item.decode("ascii", errors="ignore")
                except Exception:
                    pass

        # Step 2: If expected_uid wasn't fetched or not provided, search recent UIDs / sequence numbers
        if not target_raw_bytes:
            uids = []
            is_uid_mode = True
            try:
                search_res = mail.uid("SEARCH", None, "ALL")
                if isinstance(search_res, (tuple, list)) and len(search_res) >= 2 and search_res[0] == "OK":
                    msg_uids = search_res[1]
                    if msg_uids and msg_uids[0]:
                        uids = msg_uids[0].split() if isinstance(msg_uids[0], bytes) else str(msg_uids[0]).encode("ascii").split()
            except Exception:
                pass

            if not uids:
                try:
                    search_res = mail.search(None, "ALL")
                    if isinstance(search_res, (tuple, list)) and len(search_res) >= 2 and search_res[0] == "OK":
                        msg_uids = search_res[1]
                        if msg_uids and msg_uids[0]:
                            uids = msg_uids[0].split() if isinstance(msg_uids[0], bytes) else str(msg_uids[0]).encode("ascii").split()
                            is_uid_mode = False
                except Exception:
                    pass

            for u_b in reversed(uids[-25:]):
                curr_uid = u_b.decode("ascii", errors="ignore") if isinstance(u_b, bytes) else str(u_b)
                f_res = None
                if is_uid_mode:
                    try:
                        f_res = mail.uid("FETCH", curr_uid, "(FLAGS RFC822)")
                    except Exception:
                        pass
                if not f_res or not isinstance(f_res, (tuple, list)) or len(f_res) < 2 or f_res[0] != "OK":
                    try:
                        f_res = mail.fetch(curr_uid, "(FLAGS RFC822)")
                    except Exception:
                        pass

                if not isinstance(f_res, (tuple, list)) or len(f_res) < 2:
                    continue
                f_stat, f_data = f_res[0], f_res[1]
                if f_stat != "OK" or not f_data or not f_data[0]:
                    continue

                curr_bytes = None
                curr_flags = ""
                for item in f_data:
                    if isinstance(item, tuple):
                        if len(item) > 0 and isinstance(item[0], bytes):
                            curr_flags += item[0].decode("ascii", errors="ignore")
                        if len(item) > 1 and isinstance(item[1], bytes):
                            curr_bytes = item[1]
                    elif isinstance(item, bytes):
                        curr_flags += item.decode("ascii", errors="ignore")

                if not curr_bytes:
                    continue

                curr_msg_obj = email.message_from_bytes(curr_bytes)
                c_mid = decode_mime_header(curr_msg_obj.get("Message-ID", ""))
                c_subj, c_plain, c_html, c_att = parse_mime_body_and_attachments(curr_bytes)

                clean_mid = message_id.strip("<> \r\n\t").lower() if message_id else ""
                c_mid_clean = c_mid.strip("<> \r\n\t").lower() if c_mid else ""
                clean_rec = recipient.strip().lower() if recipient else ""
                c_to_clean = decode_mime_header(curr_msg_obj.get("To", "")).strip().lower()
                clean_vid = video_id.strip().lower() if video_id else ""

                rec_match = bool(clean_rec and c_to_clean and (clean_rec in c_to_clean or c_to_clean in clean_rec))
                mid_match = bool(clean_mid and c_mid_clean and (clean_mid == c_mid_clean or clean_mid in c_mid_clean or c_mid_clean in clean_mid))
                vid_match = bool(clean_vid and (clean_vid in c_mid_clean or clean_vid in c_subj.lower() or clean_vid in c_plain.lower()))

                if (mid_match and (rec_match or not c_to_clean)) or (vid_match and rec_match):
                    target_uid = curr_uid
                    target_raw_bytes = curr_bytes
                    target_flags_str = curr_flags
                    break

        if not target_raw_bytes:
            return False, f"Could not retrieve draft message from folder '{drafts_folder}' after append", {}

        target_subj, target_plain, target_html, target_attachments = parse_mime_body_and_attachments(target_raw_bytes)
        msg_obj = email.message_from_bytes(target_raw_bytes)
        target_to = decode_mime_header(msg_obj.get("To", ""))
        target_from = decode_mime_header(msg_obj.get("From", ""))
        target_mid = decode_mime_header(msg_obj.get("Message-ID", ""))

        f_hash = hashlib.sha256(target_plain.encode("utf-8")).hexdigest()
        ver_content = bool(target_plain) and bool(target_html) and bool(target_subj)

        ver_recipient = True
        if recipient and recipient.strip() and target_to:
            ver_recipient = recipient.strip().lower() in target_to.lower()

        ver_from = True
        if from_email and from_email.strip() and target_from:
            ver_from = from_email.strip().lower() in target_from.lower()

        draft_flag_present = True
        if "FLAGS" in target_flags_str.upper() or "\\Draft" in target_flags_str or "\\draft" in target_flags_str.lower():
            draft_flag_present = "\\Draft" in target_flags_str or "\\draft" in target_flags_str.lower()

        ver_mid = True
        if message_id and message_id.strip() and target_mid:
            exp_clean = message_id.strip("<>").lower()
            tgt_clean = target_mid.strip("<>").lower()
            ver_mid = (exp_clean in tgt_clean) or (tgt_clean in exp_clean) or (bool(video_id) and video_id.lower() in tgt_clean)

        ver_ok = ver_content and ver_recipient and ver_from and draft_flag_present and ver_mid

        metrics = {
            "video_id": video_id,
            "target_folder": clean_folder,
            "draft_uid": str(target_uid) if target_uid else "",
            "message_id": target_mid or message_id or "",
            "fetched_subject_length": len(target_subj),
            "fetched_plain_length": len(target_plain),
            "fetched_html_length": len(target_html),
            "fetched_attachments": target_attachments,
            "fetched_to": target_to,
            "fetched_from": target_from,
            "draft_flag_present": draft_flag_present,
            "fetched_body_hash": f_hash,
            "verification_passed": ver_ok,
        }

        if not ver_ok:
            reason = (
                f"Post-append verification failed in '{drafts_folder}': "
                f"content_ok={ver_content}, recipient_match={ver_recipient} ('{target_to}'), "
                f"from_match={ver_from} ('{target_from}'), draft_flag={draft_flag_present}, mid_match={ver_mid}"
            )
            return False, reason, metrics

        return True, "PASS", metrics
    except Exception as exc:
        return False, f"Post-append verification exception in '{drafts_folder}': {exc}", {}


class TitanImapDraftProvider(EmailDraftProvider):
    """
    Titan Email IMAP SSL draft provider implementation with bounded transient resilience
    and automatic target folder hierarchy management.
    
    Safety & Concurrency:
    - Strictly draft creation via IMAP APPEND (with '\\Draft' flag into designated target folder).
    - NEVER connects to or uses SMTP.
    - Thread-safe: Each draft operation uses an isolated IMAP4_SSL session.
    - Idempotency / Duplicate Safety: Checks existing drafts before APPEND on every attempt.
    - Automatic Folder Management: Idempotently creates target folder if missing before append;
      never falls back silently to root Drafts.
    """

    def __init__(
        self,
        titan_email: Optional[str] = None,
        titan_account_id: Optional[str] = None,
        titan_password: Optional[str] = None,
        imap_host: Optional[str] = None,
        imap_port: Optional[int] = None,
        drafts_folder: Optional[str] = None,
        socket_timeout: int = TITAN_SOCKET_TIMEOUT,
        max_retries: int = TITAN_MAX_RETRIES,
        backoff_seconds: float = TITAN_RETRY_BACKOFF_SECONDS,
    ) -> None:
        if not titan_email:
            # 1. First consult active run context if pipeline run is executing
            try:
                from modules.runtime_cleanup import get_global_run_context
                _rctx = get_global_run_context()
                if _rctx and getattr(_rctx, "is_active", False) and _rctx.titan_sender_email:
                    titan_email = _rctx.titan_sender_email
                    if not titan_account_id and _rctx.titan_sender_account_id:
                        titan_account_id = _rctx.titan_sender_account_id
            except Exception:
                pass

        if not titan_email:
            # 2. Consult persistent TitanAccountManager selected sender
            try:
                from modules.titan_account_manager import get_titan_account_manager
                _mgr = get_titan_account_manager()
                _sel = _mgr.get_selected_sender()
                if _sel and _sel.is_usable:
                    titan_email = _sel.email
                    if not titan_account_id:
                        titan_account_id = _sel.id
            except Exception:
                pass

        # 3. Fallback to process env or default config
        self.titan_email = (titan_email or os.getenv("TITAN_EMAIL") or TITAN_EMAIL).strip().lower()

        # If titan_account_id is still unknown, try looking it up by email
        if not titan_account_id and self.titan_email:
            try:
                from modules.titan_account_manager import get_titan_account_manager
                _mgr = get_titan_account_manager()
                _acc = _mgr.get_account(self.titan_email)
                if _acc:
                    titan_account_id = _acc.id
            except Exception:
                pass

        self.titan_account_id = titan_account_id
        self.titan_password = titan_password
        self.imap_host = imap_host or TITAN_IMAP_HOST
        self.imap_port = imap_port if imap_port is not None else TITAN_IMAP_PORT
        self.drafts_folder = drafts_folder or TITAN_DRAFTS_FOLDER
        self.socket_timeout = socket_timeout
        self.max_retries = max(1, max_retries)
        self.backoff_seconds = max(0.0, backoff_seconds)

    def _ensure_folder_exists(self, mail: imaplib.IMAP4_SSL, folder_name: str) -> str:
        """
        Idempotently ensure that the specified target IMAP folder exists.
        If missing, creates it. Never touches root folders or other folders.
        Safe against concurrent creation by multiple workers.
        """
        clean_name = folder_name.strip().strip('"')
        quoted_name = f'"{clean_name}"'

        folder_exists = False
        try:
            res = mail.select(quoted_name)
            sel_status = res[0] if isinstance(res, (tuple, list)) and len(res) > 0 else "OK"
            if sel_status == "OK":
                folder_exists = True
        except Exception:
            folder_exists = False

        if not folder_exists:
            logger.info(f"[EMAIL_DRAFTER][TITAN] Target folder {quoted_name} does not exist on Titan server. Creating...")
            c_status, c_resp = "NO", []
            try:
                c_status, c_resp = mail.create(quoted_name)
            except Exception as e:
                c_status, c_resp = "NO", [str(e).encode("utf-8")]

            # Verify by selecting (handles race condition where another concurrent worker created it)
            try:
                res = mail.select(quoted_name)
                if isinstance(res, (tuple, list)) and len(res) > 0 and res[0] == "OK":
                    folder_exists = True
            except Exception:
                folder_exists = False

            if not folder_exists and c_status != "OK":
                err_msg = f"Failed to create Titan IMAP folder {quoted_name}: status={c_status}, resp={c_resp}"
                logger.error(f"[EMAIL_DRAFTER][TITAN] {err_msg}")
                raise RuntimeError(err_msg)

            logger.info(f"[EMAIL_DRAFTER][TITAN] Successfully verified Titan IMAP folder {quoted_name}.")

        return clean_name

    def create_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Path | str = DEFAULT_QA_DIR,
        run_id: Optional[str] = None,
        worker_tag: Optional[str] = None,
        **kwargs,
    ) -> EmailDraftResult:
        from modules.generation_canary_policy import enforce_canary_boundary
        _vid_hint = getattr(getattr(input_data, "personalized_message_result", None) or input_data, "video_id", None)
        enforce_canary_boundary(
            "titan_draft_preparation",
            mode=kwargs.get("execution_mode") or kwargs.get("mode"),
            canary_mode=kwargs.get("canary_mode"),
            run_id=run_id,
            video_id=_vid_hint,
            details={"method": "TitanImapDraftProvider.create_draft"},
        )
        from modules.titan_mail_writer import get_titan_mail_writer
        writer = get_titan_mail_writer()
        kw = dict(kwargs)
        target_folder = kw.pop("drafts_folder", None) or self.drafts_folder
        w_tag = kw.pop("worker_tag", None) or worker_tag
        return writer.write_draft(
            input_data=input_data,
            mock_draft_id=mock_draft_id,
            force_refresh=force_refresh,
            qa_dir=qa_dir,
            titan_email=self.titan_email,
            titan_account_id=self.titan_account_id,
            titan_password=self.titan_password,
            imap_host=self.imap_host,
            imap_port=self.imap_port,
            drafts_folder=target_folder,
            socket_timeout=self.socket_timeout,
            max_retries=self.max_retries,
            backoff_seconds=self.backoff_seconds,
            run_id=run_id,
            worker_tag=w_tag,
            **kw,
        )


def get_draft_provider(provider_name: Optional[str] = None, **kwargs) -> EmailDraftProvider:
    """
    Factory function returning the configured EmailDraftProvider.
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    eff_op = "titan_draft_preparation" if str(provider_name or "").strip().lower() == "titan" else "email_drafting"
    enforce_canary_boundary(
        eff_op,
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        details={"method": "get_draft_provider", "provider": provider_name},
    )
    env_override = os.getenv("EMAIL_PROVIDER") or os.getenv("TAI_EMAIL_PROVIDER")
    selected = provider_name or env_override or EMAIL_PROVIDER or "titan"

    eff_provider = selected.lower().strip()
    if eff_provider == "titan":
        return TitanImapDraftProvider(**kwargs)
    elif eff_provider == "gmail":
        return GmailRestDraftProvider()
    else:
        raise ValueError(f"Unsupported email draft provider '{eff_provider}'. Expected 'titan' or 'gmail'.")


def create_email_draft(
    input_data: Union[EmailDraftInput, PersonalizedMessageResult],
    provider_name: Optional[str] = None,
    mock_draft_id: Optional[str] = None,
    force_refresh: bool = False,
    qa_dir: Path | str = DEFAULT_QA_DIR,
    access_token: Optional[str] = None,
    credentials_path: Optional[Union[str, Path]] = None,
    timeout: int = 15,
    run_id: Optional[str] = None,
    **kwargs,
) -> EmailDraftResult:
    """
    Unified entry point for Phase N.9 Email Draft Creation.
    Delegates to active EmailDraftProvider ('titan' or 'gmail').
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    _vid_hint = getattr(getattr(input_data, "personalized_message_result", None) or input_data, "video_id", None)
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=run_id,
        video_id=_vid_hint,
        details={"method": "create_email_draft", "provider": provider_name},
    )
    provider = get_draft_provider(provider_name, **kwargs)
    return provider.create_draft(
        input_data=input_data,
        mock_draft_id=mock_draft_id,
        force_refresh=force_refresh,
        qa_dir=qa_dir,
        access_token=access_token,
        credentials_path=credentials_path,
        timeout=timeout,
        run_id=run_id,
        **kwargs,
    )


def create_titan_draft(
    input_data: Union[EmailDraftInput, PersonalizedMessageResult],
    mock_draft_id: Optional[str] = None,
    force_refresh: bool = False,
    qa_dir: Path | str = DEFAULT_QA_DIR,
    titan_email: Optional[str] = None,
    titan_account_id: Optional[str] = None,
    titan_password: Optional[str] = None,
    imap_host: Optional[str] = None,
    imap_port: Optional[int] = None,
    drafts_folder: Optional[str] = None,
    socket_timeout: int = TITAN_SOCKET_TIMEOUT,
    max_retries: int = TITAN_MAX_RETRIES,
    backoff_seconds: float = TITAN_RETRY_BACKOFF_SECONDS,
    run_id: Optional[str] = None,
    worker_tag: Optional[str] = None,
    **kwargs,
) -> EmailDraftResult:
    """
    Titan Email IMAP SSL entry point for Stage N.9 Email Draft Creation.
    Delegates to TitanImapDraftProvider with target drafts folder routing.
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    _vid_hint = getattr(getattr(input_data, "personalized_message_result", None) or input_data, "video_id", None)
    enforce_canary_boundary(
        "titan_draft_preparation",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=run_id,
        video_id=_vid_hint,
        details={"method": "create_titan_draft"},
    )
    kw = dict(kwargs)
    target_folder = kw.pop("drafts_folder", None) or drafts_folder
    w_tag = kw.pop("worker_tag", None) or worker_tag
    provider = TitanImapDraftProvider(
        titan_email=titan_email,
        titan_account_id=titan_account_id,
        titan_password=titan_password,
        imap_host=imap_host,
        imap_port=imap_port,
        drafts_folder=target_folder,
        socket_timeout=socket_timeout,
        max_retries=max_retries,
        backoff_seconds=backoff_seconds,
    )
    return provider.create_draft(
        input_data=input_data,
        mock_draft_id=mock_draft_id,
        force_refresh=force_refresh,
        qa_dir=qa_dir,
        drafts_folder=target_folder,
        run_id=run_id,
        worker_tag=w_tag,
        **kw,
    )


def create_gmail_draft(
    input_data: Union[EmailDraftInput, PersonalizedMessageResult],
    access_token: Optional[str] = None,
    credentials_path: Optional[Union[str, Path]] = None,
    mock_draft_id: Optional[str] = None,
    timeout: int = 15,
    force_refresh: bool = False,
    qa_dir: Path | str = DEFAULT_QA_DIR,
    **kwargs,
) -> EmailDraftResult:
    """
    Backward-compatible entry point for Stage N.9 Email Draft Creation using Gmail REST API.
    Delegates to GmailRestDraftProvider via provider_name='gmail'.
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    _vid_hint = getattr(getattr(input_data, "personalized_message_result", None) or input_data, "video_id", None)
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        video_id=_vid_hint,
        details={"method": "create_gmail_draft"},
    )
    return create_email_draft(
        input_data=input_data,
        provider_name="gmail",
        mock_draft_id=mock_draft_id,
        force_refresh=force_refresh,
        qa_dir=qa_dir,
        access_token=access_token,
        credentials_path=credentials_path,
        timeout=timeout,
        **kwargs,
    )


def save_email_draft_result(
    result: EmailDraftResult,
    output_dir: Optional[Union[str, Path]] = None,
    **kwargs,
) -> Path:
    """
    Persist an EmailDraftResult instance to data/qa/{video_id}/email_draft_result.json.
    """
    from modules.generation_canary_policy import enforce_canary_boundary
    enforce_canary_boundary(
        "email_drafting",
        mode=kwargs.get("execution_mode") or kwargs.get("mode"),
        canary_mode=kwargs.get("canary_mode"),
        run_id=kwargs.get("run_id"),
        video_id=getattr(result, "video_id", None),
        details={"method": "save_email_draft_result"},
    )
    if output_dir:
        target_dir = resolve_runtime_qa_dir(output_dir, video_id=result.video_id, includes_video_subdir=True)
    else:
        target_dir = resolve_runtime_qa_dir(None, video_id=result.video_id)

    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / "email_draft_result.json"

    out_path.write_text(json.dumps(result.model_dump(), indent=2), encoding="utf-8")
    logger.info(f"[EMAIL_DRAFTER] Persisted draft result artifact to {out_path}")
    return out_path


def send_email(
    *args: Any,
    execution_mode: Optional[str] = None,
    canary_mode: Optional[bool] = None,
    run_id: Optional[str] = None,
    video_id: Optional[str] = None,
    recipient: Optional[str] = None,
    **kwargs: Any,
) -> Any:
    """
    Fail-closed send guard: email sending is disabled under TAI DRAFT_ONLY architecture
    and explicitly rejected in GENERATION_ONLY_CANARY mode before any external invocation.
    """
    from modules.generation_canary_policy import guard_email_send_operation
    guard_email_send_operation(
        mode=execution_mode,
        canary_mode=canary_mode,
        run_id=run_id,
        video_id=video_id,
        recipient=recipient,
    )
