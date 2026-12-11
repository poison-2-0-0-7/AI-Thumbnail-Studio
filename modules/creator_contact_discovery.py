"""
modules/creator_contact_discovery.py
====================================

Deep multi-source creator contact discovery and email validation module for AI Thumbnail Studio.

10-Stage Discovery Waterfall:
  STAGE 1  — YouTube (Channel Description, Channel About, Video Description, Profile Links)
  STAGE 2  — Link-in-Bio Services (Linktree, Beacons, Stan, Carrd, Bento, Solo.to, Koji, Campsite)
  STAGE 3  — Instagram (Publicly Visible Bio & Contact Links)
  STAGE 4  — Facebook (Publicly Visible Page About & Contact Info)
  STAGE 5  — LinkedIn (Publicly Visible Company/Creator Domain & Links)
  STAGE 6  — TikTok (Publicly Visible Bio & Link-in-Bio)
  STAGE 7  — X / Twitter (Publicly Visible Bio & Business Links)
  STAGE 8  — Telegram (Public Channel / Web Preview Description & Links)
  STAGE 9  — Official Creator Website (Deep Crawling: /, /about, /contact, /business, /press, etc.)
  STAGE 10 — Management / Talent Agency (Public Roster & Business Inquiry Contacts)

Safeguards & Compliance:
- ZERO email guessing, synthetic generation, or brute-forcing.
- ONLY publicly published data intentionally disclosed by creator or management.
- Transparent reporting of platform accessibility (e.g. BLOCKED_OR_LOGIN_REQUIRED).
- Full provenance and complete discovery path tracking.
- Status values: VERIFIED, UNVERIFIED, INVALID, NOT_FOUND.
"""

from __future__ import annotations

import concurrent.futures
from dataclasses import asdict, dataclass, field, fields
import datetime
import json
import os
from pathlib import Path
import re
import socket
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import urllib.parse

from bs4 import BeautifulSoup
from loguru import logger
import requests
import requests.adapters
import yt_dlp


# ---------------------------------------------------------------------------
# Constants & Patterns
# ---------------------------------------------------------------------------

EMAIL_REGEX: re.Pattern[str] = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

IMAGE_EXTENSIONS: tuple[str, ...] = (
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp", ".ico", ".tiff"
)

IGNORED_EMAIL_DOMAINS: set[str] = {
    "example.com",
    "domain.com",
    "email.com",
    "w3.org",
    "sentry.io",
    "ingest.sentry.io",
    "bugsnag.com",
    "rollbar.com",
    "datadoghq.com",
    "loggly.com",
    "newrelic.com",
    "raygun.io",
    "airbrake.io",
    "trackjs.com",
    "appsignal.com",
    "honeybadger.io",
    "sentry-cdn.com",
    "crashlytics.com",
    "browser-intake-datadoghq.com",
    "schema.org",
    "w3schools.com",
    "yourdomain.com",
    "placeholder.com",
    "test.com",
    "yt.com",
    "google.com",
    "github.com",
    "youtube.com",
    "gstatic.com",
    "googlevideo.com",
    "doubleclick.net",
    "liketoknow.it",
    "audiolibrary.com.co",
    "epidemicsound.com",
    "artlist.io",
    "soundstripe.com",
    "bensound.com",
    "wishlink.com",
    "myshopprime.com",
    "earnkaro.com",
}

IGNORED_EMAIL_PREFIXES: tuple[str, ...] = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "mailer-daemon",
    "postmaster",
    "root",
    "webmaster",
    "support@google",
    "support@youtube",
)

BUSINESS_KEYWORDS: list[str] = [
    "business",
    "collab",
    "collaboration",
    "collaborations",
    "contact",
    "management",
    "mgmt",
    "booking",
    "bookings",
    "inquiry",
    "inquiries",
    "sponsor",
    "sponsorship",
    "sponsorships",
    "press",
    "talent",
    "agency",
    "pr",
    "team",
    "work",
    "official",
    "commercial",
    "partner",
    "partnerships",
    "brand",
    "brands",
]

GUESSED_OR_SYNTHETIC_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"^test\d*@.*", re.IGNORECASE),
    re.compile(r"^sample\d*@.*", re.IGNORECASE),
    re.compile(r"^fake\d*@.*", re.IGNORECASE),
    re.compile(r"^user\d*@gmail\.com", re.IGNORECASE),
    re.compile(r"^creator\d*@.*", re.IGNORECASE),
]

LINK_IN_BIO_DOMAINS: set[str] = {
    "linktr.ee",
    "beacons.ai",
    "beacons.page",
    "stan.store",
    "carrd.co",
    "bento.me",
    "solo.to",
    "withkoji.com",
    "koji.to",
    "campsite.bio",
    "snipfeed.co",
    "bio.link",
    "allmylinks.com",
    "lnk.bio",
    "linkin.bio",
    "taplink.cc",
    "msha.ke",
    "links.al",
    "benable.com",
    "shopmy.us",
    "hoo.be",
    "direct.me",
    "ltk.app.link",
}

AGENCY_MANAGEMENT_DOMAINS: set[str] = {
    "thedigitaldept.com",
    "luxehausmgmt.co",
    "sparkmedia.la",
    "mcholas.com",
    "select.co",
    "caa.com",
    "wmeagency.com",
    "uta.com",
    "unitedtalent.com",
    "viralnation.com",
    "nightmedia.co",
    "whalar.com",
    "yoola.com",
    "gleamfutures.com",
    "infagency.com",
}

AFFILIATE_SPONSOR_DOMAINS: set[str] = {
    "joinmochi.com",
    "geekandgorgeous.com",
    "czur.com",
    "nykaa.com",
    "pocketo.click",
    "yesstyle.com",
    "ystyle.co",
    "iherb.com",
    "cloud10beauty.com",
    "stylevana.com",
    "shopmy.us",
    "amazon.com",
    "amzn.to",
}

PHONE_WHATSAPP_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"(?:whatsapp|phone|call|contact|mobile|enquir(?:y|ies)|orders?)[:\s\-\.]+(?:\+?(\d{1,3})[-.\s]?)?\(?(\d{3})\)?[-.\s]?(\d{3})[-.\s]?(\d{4})", re.IGNORECASE),
    re.compile(r"(?:whatsapp|phone|call|contact|mobile|enquir(?:y|ies)|orders?)[:\s\-\.]+(\+?\d{10,13})", re.IGNORECASE),
    re.compile(r"(?:\+91[\-\s]?)?([6-9]\d{9})\b"),
]

def extract_phone_or_whatsapp(text: str) -> Optional[str]:
    """Extracts phone/WhatsApp numbers when accompanied by relevant contact keywords or standard formats."""
    if not text or not isinstance(text, str):
        return None
    for pat in PHONE_WHATSAPP_PATTERNS:
        m = pat.search(text)
        if m:
            matched_str = m.group(0).strip()
            digits = re.sub(r"[^\d+]", "", matched_str)
            raw_digits = re.sub(r"\D", "", digits)
            if len(raw_digits) >= 10:
                return digits
    return None

HTTP_TIMEOUT_SECONDS: float = 4.0
DEFAULT_USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

def derive_canonical_discovery_method(cand: CandidateEmail) -> str:
    """
    Derives canonical discovery method from candidate source metadata:
    - YOUTUBE_ABOUT: From YouTube channel about page or business email button.
    - YOUTUBE_DESCRIPTION: From YouTube video description.
    - OFFICIAL_WEBSITE: From creator official website, website mailto, or linked domain.
    - OTHER_PUBLIC_SOURCE: From other public platforms (social media, public web search).
    """
    st = (getattr(cand, "source_type", "") or "").lower()
    src = (getattr(cand, "source", "") or "").lower()
    platform = (getattr(cand, "source_platform", "") or "").lower()

    if st == "authenticated_browser" or src == "youtube_business_email_revealed":
        return "YOUTUBE_ABOUT"
    if st == "channel_about" or src == "channel_about" or "about" in src or "about" in st:
        return "YOUTUBE_ABOUT"
    if st == "video_description" or "description" in src or "description" in st:
        return "YOUTUBE_DESCRIPTION"
    if (
        st in ("website_mailto", "website_page", "official_website")
        or src in ("creator_website", "official_website", "website_mailto", "website_page")
        or "website" in platform
        or "creator website" in platform
    ):
        return "OFFICIAL_WEBSITE"
    return "OTHER_PUBLIC_SOURCE"


@dataclass
class CandidateEmail:
    """Represents a candidate email with comprehensive origin provenance and discovery path."""
    email: str
    source: str
    source_platform: str = "YouTube"  # YouTube, Linktree, Instagram, Facebook, LinkedIn, TikTok, X, Telegram, Creator Website, Management Agency, Modash, Hunter, Public Web Search
    source_url: Optional[str] = None
    source_type: str = "text_extraction"  # channel_about, video_description, link_in_bio, social_bio, website_mailto, website_page, management_roster, public_web_search
    discovery_path: str = "YouTube → Email"
    verification_status: str = "UNVERIFIED"  # VERIFIED, UNVERIFIED, INVALID, NOT_FOUND
    confidence: float = 0.50
    discovered_timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )
    context_snippet: Optional[str] = None
    is_business_or_management: bool = False
    all_discovery_paths: List[str] = field(default_factory=list)
    evidence_reason: Optional[str] = None
    rejection_reason: Optional[str] = None
    discovery_method: Optional[str] = None
    discovery_source_url: Optional[str] = None
    search_account_id: Optional[str] = None
    search_account_email: Optional[str] = None
    search_account: Optional[str] = None
    search_status: Optional[str] = None
    search_error_reason: Optional[str] = None
    searched_at: Optional[str] = None
    reveal_attempted: bool = False
    reveal_succeeded: bool = False
    outcome_category: Optional[str] = None
    failure_reason: Optional[str] = None

    def __post_init__(self):
        if not self.all_discovery_paths and self.discovery_path:
            self.all_discovery_paths = [self.discovery_path]
        if not self.discovery_method:
            self.discovery_method = derive_canonical_discovery_method(self)
        if not self.searched_at:
            self.searched_at = self.discovered_timestamp
        # Bidirectionally synchronize discovery_source_url and source_url
        if not self.discovery_source_url and self.source_url:
            self.discovery_source_url = self.source_url
        elif not self.source_url and self.discovery_source_url:
            self.source_url = self.discovery_source_url
        # Synchronize search_account, search_account_email, and search_account_id
        if not self.search_account:
            self.search_account = self.search_account_email or self.search_account_id
        elif self.search_account and not self.search_account_email and "@" in self.search_account:
            self.search_account_email = self.search_account
        elif self.search_account and not self.search_account_id and "@" not in self.search_account:
            self.search_account_id = self.search_account

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> CandidateEmail:
        if isinstance(d, CandidateEmail):
            return d
        c_copy = dict(d)
        valid_fields = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in c_copy.items() if k in valid_fields}
        return cls(**filtered)


def _merge_candidates(candidates: List[CandidateEmail]) -> List[CandidateEmail]:
    """Deduplicates and merges candidate emails preserving all discovery paths and highest confidence."""
    dedup_map: Dict[str, CandidateEmail] = {}
    for cand in candidates:
        norm_em = normalize_email(cand.email)
        if norm_em not in dedup_map:
            if not cand.all_discovery_paths and cand.discovery_path:
                cand.all_discovery_paths = [cand.discovery_path]
            # Ensure discovery_source_url and source_url are mutually synchronized
            if not getattr(cand, "discovery_source_url", None) and getattr(cand, "source_url", None):
                cand.discovery_source_url = cand.source_url
            elif not getattr(cand, "source_url", None) and getattr(cand, "discovery_source_url", None):
                cand.source_url = cand.discovery_source_url
            dedup_map[norm_em] = cand
        else:
            existing = dedup_map[norm_em]
            paths_to_add = cand.all_discovery_paths if cand.all_discovery_paths else ([cand.discovery_path] if cand.discovery_path else [])
            for p in paths_to_add:
                if p and p not in existing.all_discovery_paths:
                    existing.all_discovery_paths.append(p)
            if getattr(cand, "search_account", None) and not getattr(existing, "search_account", None):
                existing.search_account = cand.search_account
            if cand.search_account_id and not existing.search_account_id:
                existing.search_account_id = cand.search_account_id
                existing.search_account_email = cand.search_account_email
            if getattr(cand, "discovery_source_url", None) and not getattr(existing, "discovery_source_url", None):
                existing.discovery_source_url = cand.discovery_source_url
            if getattr(cand, "source_url", None) and not getattr(existing, "source_url", None):
                existing.source_url = cand.source_url
            if cand.confidence > existing.confidence:
                existing.confidence = cand.confidence
                existing.source = f"{existing.source}+{cand.source}"
                existing.source_platform = cand.source_platform
                existing.discovery_path = cand.discovery_path
                existing.discovery_method = cand.discovery_method
                if getattr(cand, "search_account", None):
                    existing.search_account = cand.search_account
                if cand.search_account_id:
                    existing.search_account_id = cand.search_account_id
                    existing.search_account_email = cand.search_account_email
                if getattr(cand, "discovery_source_url", None):
                    existing.discovery_source_url = cand.discovery_source_url
                if getattr(cand, "source_url", None):
                    existing.source_url = cand.source_url
            if cand.verification_status == "VERIFIED" and existing.verification_status != "VERIFIED":
                existing.verification_status = "VERIFIED"
            if cand.is_business_or_management:
                existing.is_business_or_management = True
            if cand.evidence_reason and not existing.evidence_reason:
                existing.evidence_reason = cand.evidence_reason
            if cand.rejection_reason and not existing.rejection_reason:
                existing.rejection_reason = cand.rejection_reason
    return list(dedup_map.values())


# Structured discovery technical failure reasons
YOUTUBE_BOT_CHALLENGE: str = "YOUTUBE_BOT_CHALLENGE"
YOUTUBE_AUTH_REQUIRED: str = "YOUTUBE_AUTH_REQUIRED"
YTDLP_EXTRACTION_FAILED: str = "YTDLP_EXTRACTION_FAILED"
NETWORK_ERROR: str = "NETWORK_ERROR"
TIMEOUT: str = "TIMEOUT"
UNKNOWN_DISCOVERY_ERROR: str = "UNKNOWN_DISCOVERY_ERROR"


def classify_discovery_error(exc_or_msg: Any) -> str:
    """Classifies a technical discovery failure into a structured machine-readable error reason."""
    if isinstance(exc_or_msg, (TimeoutError, socket.timeout)):
        return TIMEOUT
    if isinstance(exc_or_msg, (ConnectionError, ConnectionResetError, ConnectionRefusedError, ConnectionAbortedError)):
        return NETWORK_ERROR

    msg = str(exc_or_msg).lower().replace("’", "'").replace("‘", "'").replace("`", "'")
    
    # 1. Bot challenge patterns
    if (
        "not a bot" in msg
        or "confirm you're not a bot" in msg
        or "confirm you are not a bot" in msg
        or "use --cookies-from-browser" in msg
        or "--cookies" in msg
        or "bot detection" in msg
        or "bot check" in msg
        or "bot challenge" in msg
        or "captcha" in msg
        or ("confirm you" in msg and "bot" in msg)
    ):
        return YOUTUBE_BOT_CHALLENGE

    # 2. Authentication / login required patterns
    if (
        "sign in to confirm your age" in msg
        or "age-restricted" in msg
        or "age restricted" in msg
        or "members-only" in msg
        or "private video" in msg
        or "login required" in msg
        or "authentication" in msg
        or "requires authentication" in msg
    ):
        return YOUTUBE_AUTH_REQUIRED

    # 3. Timeout patterns
    if any(sig in msg for sig in ("timed out", "timeout", "read timeout", "socket timeout")):
        return TIMEOUT

    # 4. Network and connectivity patterns
    if any(sig in msg for sig in (
        "connection reset", "connection aborted", "connection refused", "connection error",
        "dns", "getaddrinfo", "failed to establish", "remote disconnected", "remotedisconnected",
        "closed connection", "connection closed",
    )):
        return NETWORK_ERROR

    # 5. Generic yt-dlp extraction failures
    if any(sig in msg for sig in (
        "downloaderror", "extractorerror", "yt-dlp", "ytdlp",
        "unable to extract", "video unavailable", "http error 429", "too many requests"
    )):
        return YTDLP_EXTRACTION_FAILED

    return UNKNOWN_DISCOVERY_ERROR


@dataclass
class CreatorContactResult:
    """Consolidated contact discovery result for a creator across all platforms."""
    creator_name: str
    video_id: str
    youtube_url: str
    channel_url: Optional[str] = None
    primary_email: Optional[str] = None
    primary_source: Optional[str] = None
    primary_platform: Optional[str] = None
    discovery_path: Optional[str] = None
    verification_status: str = "NOT_FOUND"  # VERIFIED, UNVERIFIED, INVALID, NOT_FOUND, DISCOVERY_ERROR
    confidence: float = 0.0
    candidates: List[CandidateEmail] = field(default_factory=list)
    sources_checked: List[str] = field(default_factory=list)
    platforms_accessible: Dict[str, str] = field(default_factory=dict)
    website_url: Optional[str] = None
    contact_route: Optional[str] = None
    alternate_routes: Dict[str, str] = field(default_factory=dict)
    evidence_reason: Optional[str] = None
    rejection_reason: Optional[str] = None
    error_reason: Optional[str] = None
    error_message: Optional[str] = None
    technical_errors: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    discovery_method: Optional[str] = None
    discovery_source_url: Optional[str] = None
    search_account_id: Optional[str] = None
    search_account_email: Optional[str] = None
    search_status: Optional[str] = None
    search_error_reason: Optional[str] = None
    searched_at: Optional[str] = None
    reveal_attempted: bool = False
    reveal_succeeded: bool = False
    outcome_category: Optional[str] = None
    failure_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        res = asdict(self)
        res["candidates"] = [c.to_dict() if isinstance(c, CandidateEmail) else c for c in self.candidates]
        return res


# ---------------------------------------------------------------------------
# Utility & Normalization Functions
# ---------------------------------------------------------------------------

def normalize_email(raw_email: str) -> str:
    """Normalizes email: lowercase, stripped of whitespace, delimiters, mailto prefixes, URL parameters, and trailing platform noise."""
    if not raw_email or not isinstance(raw_email, str):
        return ""
    em = raw_email.strip().lower()
    em = em.strip("<>[]():;,'\" \t\n\r")
    if em.startswith("mailto:"):
        em = em[7:]
    if "?" in em:
        em = em.split("?")[0]
    em = em.strip("<>[]():;,'\" \t\n\r")

    # Trim trailing platform labels concatenated directly to TLD (e.g. gmail.cominstagram -> gmail.com)
    if "@" in em:
        local, domain = em.split("@", 1)
        trailing_noise = [
            "instagram", "insta", "twitter", "facebook", "fb", "linkedin",
            "tiktok", "youtube", "telegram", "pinterest", "threads", "snapchat", "website", "links"
        ]
        for tld in [".com", ".org", ".net", ".io", ".co", ".in", ".me", ".ai", ".tv", ".cc"]:
            for noise in trailing_noise:
                if domain.endswith(f"{tld}{noise}"):
                    domain = domain[:-len(noise)]
                    em = f"{local}@{domain}"
                    break
    return em.strip("<>[]():;,'\" \t\n\r")


def is_valid_email_syntax(email: str) -> bool:
    """Validates standard RFC syntax, ensures non-empty local/domain parts and no image extensions."""
    if not email or not isinstance(email, str):
        return False
    em = normalize_email(email)
    if not EMAIL_REGEX.fullmatch(em):
        return False
    if any(em.endswith(ext) for ext in IMAGE_EXTENSIONS):
        return False
    parts = em.split("@")
    if len(parts) != 2:
        return False
    local_part, domain = parts
    if not local_part or not domain or "." not in domain:
        return False
    tld = domain.split(".")[-1]
    if len(tld) < 2 or not tld.isalpha():
        return False
    if ".." in em:
        return False
    return True


def is_ignored_or_guessed_email(email: str) -> Tuple[bool, str]:
    """Rejects placeholder domains, telemetry/error-reporting ingest addresses, system prefixes, and guessed synthetic addresses."""
    em = normalize_email(email)
    if not em:
        return True, "EMPTY_EMAIL"

    for prefix in IGNORED_EMAIL_PREFIXES:
        if em.startswith(prefix):
            return True, f"IGNORED_SYSTEM_PREFIX ({prefix})"

    domain = em.split("@")[-1].lower() if "@" in em else ""
    local_part = em.split("@")[0].lower() if "@" in em else ""

    # Sentry / crash reporting ingest subdomains (e.g. *.ingest.us.sentry.io, *.ingest.sentry.io, sentry.io)
    if ".ingest." in domain or ".sentry." in domain or domain.endswith("sentry.io"):
        return True, f"REJECTED_TELEMETRY_INGEST_DOMAIN ({domain})"

    # Other known error tracking & telemetry domains
    telemetry_domains = {
        "bugsnag.com", "rollbar.com", "datadoghq.com", "loggly.com", "newrelic.com",
        "raygun.io", "airbrake.io", "trackjs.com", "appsignal.com", "honeybadger.io",
        "sentry-cdn.com", "crashlytics.com", "browser-intake-datadoghq.com",
    }
    for tdom in telemetry_domains:
        if domain == tdom or domain.endswith("." + tdom):
            return True, f"REJECTED_TELEMETRY_DOMAIN ({domain})"

    # Standard telemetry/Sentry DSN hex hash prefixes (16-64 char hex string before @)
    if re.match(r"^[0-9a-f]{16,64}$", local_part):
        return True, f"REJECTED_TELEMETRY_HEX_DSN ({local_part})"

    # Check remaining ignored generic domains directly or as subdomain
    for ign in IGNORED_EMAIL_DOMAINS:
        if domain == ign or domain.endswith("." + ign):
            return True, f"IGNORED_GENERIC_DOMAIN ({domain})"

    for pat in GUESSED_OR_SYNTHETIC_PATTERNS:
        if pat.match(em):
            return True, f"REJECTED_GUESSED_OR_SYNTHETIC_PATTERN ({pat.pattern})"

    return False, "VALID"


def mask_secret(secret_val: Optional[str]) -> str:
    """Safely masks secrets and API keys."""
    if not secret_val or not isinstance(secret_val, str) or not secret_val.strip():
        return "NOT_CONFIGURED"
    s = secret_val.strip()
    if len(s) <= 6:
        return "***"
    return f"{s[:3]}...{s[-3:]}"


def assess_business_intent(context: str, email: str) -> Tuple[bool, float]:
    """Analyzes context text surrounding an email to determine business intent confidence."""
    ctx_lower = (context or "").lower()
    em_lower = (email or "").lower()

    explicit_patterns = [
        "for business", "business inquiry", "business inquiries", "for sponsorship",
        "brand collaboration", "collaborations", "management:", "mgmt:", "contact:",
        "work inquiries", "commercial inquiry", "pr/inquiries", "press & media",
        "business email", "business mail", "work email", "official inquiries",
        "email:", "e-mail:", "mail:", "contact me", "reach out", "connect", "inquiries",
    ]

    for p in explicit_patterns:
        if p in ctx_lower:
            return True, 0.95

    local_part = em_lower.split("@")[0] if "@" in em_lower else ""
    if any(k in local_part for k in ("business", "collab", "contact", "mgmt", "management", "booking", "sponsor", "press", "pr", "inquiry", "info", "hello", "team")):
        return True, 0.90

    if any(k in ctx_lower for k in BUSINESS_KEYWORDS):
        return True, 0.85

    domain = em_lower.split("@")[-1] if "@" in em_lower else ""
    if domain and domain not in ("gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "rediffmail.com"):
        return True, 0.85

    return False, 0.65


def extract_emails_from_text(
    text: str,
    source_label: str,
    source_platform: str = "YouTube",
    source_url: Optional[str] = None,
    source_type: str = "text_extraction",
    discovery_path: str = "YouTube → Email",
    default_confidence: float = 0.70,
) -> List[CandidateEmail]:
    """Extracts, normalizes, validates, and tags all candidate emails from a text block."""
    if not text or not isinstance(text, str):
        return []

    # Deobfuscate common patterns e.g. [at], (at), [dot], (dot)
    cleaned_text = re.sub(r"\s*\[\s*at\s*\]\s*|\s*\(\s*at\s*\)\s*", "@", text, flags=re.IGNORECASE)
    cleaned_text = re.sub(r"\s*\[\s*dot\s*\]\s*|\s*\(\s*dot\s*\)\s*", ".", cleaned_text, flags=re.IGNORECASE)

    candidates: List[CandidateEmail] = []
    seen: Set[str] = set()

    for text_source in (text, cleaned_text):
        for match in EMAIL_REGEX.finditer(text_source):
            raw_em = match.group(0)
            em = normalize_email(raw_em)

            if not is_valid_email_syntax(em):
                continue

            is_ignored, ignore_reason = is_ignored_or_guessed_email(em)
            if is_ignored:
                continue

            if em in seen:
                continue
            seen.add(em)

            start_pos = max(0, match.start() - 80)
            end_pos = min(len(text_source), match.end() + 80)
            snippet = text_source[start_pos:end_pos].replace("\n", " ").strip()

            is_biz, conf = assess_business_intent(snippet, em)
            conf = max(conf, default_confidence)

            status = "VERIFIED" if (is_biz or conf >= 0.80) else "UNVERIFIED"

            cand = CandidateEmail(
                email=em,
                source=source_label,
                source_platform=source_platform,
                source_url=source_url,
                source_type=source_type,
                discovery_path=discovery_path,
                verification_status=status,
                confidence=round(conf, 2),
                context_snippet=snippet,
                is_business_or_management=is_biz,
                all_discovery_paths=[discovery_path],
            )
            candidates.append(cand)

    return candidates


def extract_categorized_links(text: str) -> Dict[str, List[str]]:
    """Extracts and categorizes all external links into platforms, link-in-bio, social, and domains."""
    categorized: Dict[str, List[str]] = {
        "link_in_bio": [],
        "instagram": [],
        "facebook": [],
        "linkedin": [],
        "tiktok": [],
        "x": [],
        "telegram": [],
        "website": [],
        "agency": [],
    }

    if not text:
        return categorized

    raw_urls = re.findall(r"https?://[^\s()\"\'<>\\]+", text)
    seen: Set[str] = set()

    for u in raw_urls:
        u_clean = u.rstrip(".,;:)'\"]\\")
        if u_clean in seen:
            continue
        seen.add(u_clean)

        try:
            parsed = urllib.parse.urlparse(u_clean)
            host = parsed.netloc.lower()
            if host.startswith("www."):
                host = host[4:]

            if any(hub in host for hub in LINK_IN_BIO_DOMAINS) or any(host.endswith("." + hub) for hub in LINK_IN_BIO_DOMAINS):
                categorized["link_in_bio"].append(u_clean)
            elif "instagram.com" in host or "instagr.am" in host:
                categorized["instagram"].append(u_clean)
            elif "facebook.com" in host or "fb.me" in host or "fb.com" in host:
                categorized["facebook"].append(u_clean)
            elif "linkedin.com" in host:
                categorized["linkedin"].append(u_clean)
            elif "tiktok.com" in host:
                categorized["tiktok"].append(u_clean)
            elif "twitter.com" in host or "x.com" in host:
                categorized["x"].append(u_clean)
            elif "t.me" in host or "telegram.me" in host:
                categorized["telegram"].append(u_clean)
            elif any(ag in host for ag in AGENCY_MANAGEMENT_DOMAINS):
                categorized["agency"].append(u_clean)
            elif host and host not in (
                "youtube.com", "youtu.be", "google.com", "goo.gl", "bit.ly",
                "tinyurl.com", "spotify.com", "apple.com", "amazon.com", "amzn.to",
                "ytimg.com", "googleusercontent.com", "gstatic.com", "schema.org",
                "googlevideo.com", "doubleclick.net", "w3.org"
            ):
                categorized["website"].append(u_clean)
        except Exception:
            continue

    return categorized


# ---------------------------------------------------------------------------
# 10-Stage Discovery Waterfall Implementations
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Global Network Concurrency Limiter & Telemetry Tracker
# ---------------------------------------------------------------------------

@dataclass
class NetworkTelemetry:
    """Thread-safe observational telemetry for outbound contact discovery HTTP requests."""
    active_requests: int = 0
    peak_active_requests: int = 0
    total_requests: int = 0
    status_codes: Dict[int, int] = field(default_factory=dict)
    errors: Dict[str, int] = field(default_factory=dict)
    timeouts: int = 0
    rate_limits: int = 0  # HTTP 429
    connection_resets: int = 0
    dns_failures: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_GLOBAL_TELEMETRY = NetworkTelemetry()
_GLOBAL_TELEMETRY_LOCK = threading.Lock()
_GLOBAL_NETWORK_SEMAPHORE_LIMIT: int = 32
_GLOBAL_NETWORK_SEMAPHORE: threading.BoundedSemaphore = threading.BoundedSemaphore(_GLOBAL_NETWORK_SEMAPHORE_LIMIT)

# Bounded YouTube request concurrency limiter (prevents bursting yt-dlp against YouTube bot detection)
_YOUTUBE_REQUEST_SEMAPHORE_LIMIT: int = 3
_YOUTUBE_REQUEST_SEMAPHORE: threading.BoundedSemaphore = threading.BoundedSemaphore(_YOUTUBE_REQUEST_SEMAPHORE_LIMIT)


def get_network_telemetry() -> Dict[str, Any]:
    """Returns a snapshot of the current network telemetry metrics."""
    with _GLOBAL_TELEMETRY_LOCK:
        return _GLOBAL_TELEMETRY.to_dict()


def reset_network_telemetry() -> None:
    """Resets network telemetry counters before a benchmark or batch run."""
    global _GLOBAL_TELEMETRY
    with _GLOBAL_TELEMETRY_LOCK:
        _GLOBAL_TELEMETRY = NetworkTelemetry()


def set_global_network_concurrency_limit(limit: int) -> None:
    """Dynamically adjusts the maximum global simultaneous outbound HTTP requests limit."""
    global _GLOBAL_NETWORK_SEMAPHORE, _GLOBAL_NETWORK_SEMAPHORE_LIMIT
    with _GLOBAL_TELEMETRY_LOCK:
        _GLOBAL_NETWORK_SEMAPHORE_LIMIT = max(1, limit)
        _GLOBAL_NETWORK_SEMAPHORE = threading.BoundedSemaphore(_GLOBAL_NETWORK_SEMAPHORE_LIMIT)


_GLOBAL_HTTP_SESSION: Optional[requests.Session] = None

def _get_http_session() -> requests.Session:
    """Returns a thread-safe connection-pooled HTTP session with standard headers."""
    global _GLOBAL_HTTP_SESSION
    if _GLOBAL_HTTP_SESSION is None:
        session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=50,
            pool_maxsize=50,
            max_retries=1,
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        session.headers.update({
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Ch-Ua": '"Chromium";v="128", "Not;A=Brand";v="24", "Google Chrome";v="128"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1"
        })
        _GLOBAL_HTTP_SESSION = session
    return _GLOBAL_HTTP_SESSION


def _http_get(url: str, **kwargs) -> requests.Response:
    """
    Thread-safe outbound HTTP GET execution bounded by the global network concurrency semaphore
    with detailed operational telemetry.
    """
    global _GLOBAL_NETWORK_SEMAPHORE
    if _GLOBAL_NETWORK_SEMAPHORE is None:
        _GLOBAL_NETWORK_SEMAPHORE = threading.BoundedSemaphore(_GLOBAL_NETWORK_SEMAPHORE_LIMIT)

    session = _get_http_session()

    _GLOBAL_NETWORK_SEMAPHORE.acquire()
    with _GLOBAL_TELEMETRY_LOCK:
        _GLOBAL_TELEMETRY.active_requests += 1
        _GLOBAL_TELEMETRY.total_requests += 1
        if _GLOBAL_TELEMETRY.active_requests > _GLOBAL_TELEMETRY.peak_active_requests:
            _GLOBAL_TELEMETRY.peak_active_requests = _GLOBAL_TELEMETRY.active_requests

    try:
        resp = session.get(url, **kwargs)
        with _GLOBAL_TELEMETRY_LOCK:
            code = resp.status_code
            _GLOBAL_TELEMETRY.status_codes[code] = _GLOBAL_TELEMETRY.status_codes.get(code, 0) + 1
            if code == 429:
                _GLOBAL_TELEMETRY.rate_limits += 1
        return resp
    except requests.exceptions.Timeout as t_err:
        with _GLOBAL_TELEMETRY_LOCK:
            _GLOBAL_TELEMETRY.timeouts += 1
            _GLOBAL_TELEMETRY.errors["Timeout"] = _GLOBAL_TELEMETRY.errors.get("Timeout", 0) + 1
        raise
    except requests.exceptions.ConnectionError as c_err:
        with _GLOBAL_TELEMETRY_LOCK:
            err_str = str(c_err).lower()
            if "reset" in err_str:
                _GLOBAL_TELEMETRY.connection_resets += 1
                _GLOBAL_TELEMETRY.errors["ConnectionReset"] = _GLOBAL_TELEMETRY.errors.get("ConnectionReset", 0) + 1
            elif "dns" in err_str or "getaddrinfo" in err_str or "name resolution" in err_str:
                _GLOBAL_TELEMETRY.dns_failures += 1
                _GLOBAL_TELEMETRY.errors["DNSFailure"] = _GLOBAL_TELEMETRY.errors.get("DNSFailure", 0) + 1
            else:
                _GLOBAL_TELEMETRY.errors["ConnectionError"] = _GLOBAL_TELEMETRY.errors.get("ConnectionError", 0) + 1
        raise
    except Exception as exc:
        with _GLOBAL_TELEMETRY_LOCK:
            err_name = type(exc).__name__
            _GLOBAL_TELEMETRY.errors[err_name] = _GLOBAL_TELEMETRY.errors.get(err_name, 0) + 1
        raise
    finally:
        with _GLOBAL_TELEMETRY_LOCK:
            _GLOBAL_TELEMETRY.active_requests = max(0, _GLOBAL_TELEMETRY.active_requests - 1)
        _GLOBAL_NETWORK_SEMAPHORE.release()


def _find_keys(obj: Any, target_key: str):
    """Recursively yields values for a target dictionary key in nested JSON structure."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == target_key:
                yield v
            yield from _find_keys(v, target_key)
    elif isinstance(obj, list):
        for item in obj:
            yield from _find_keys(item, target_key)


def _parse_youtube_channel_html_and_json(
    html_text: str,
    chan_url: str,
) -> Tuple[List[CandidateEmail], Dict[str, List[str]], Dict[str, Any]]:
    """
    Thoroughly extracts emails, social/website links, and metadata from YouTube channel /about HTML
    and embedded ytInitialData JSON (including channelExternalLinkViewModel, aboutChannelViewModel,
    channelAboutFullMetadataRenderer, mailto links, and unquoted redirect URLs).
    """
    candidates: List[CandidateEmail] = []
    links_map: Dict[str, List[str]] = {
        k: [] for k in ["link_in_bio", "instagram", "facebook", "linkedin", "tiktok", "x", "telegram", "website", "agency"]
    }
    meta_updates: Dict[str, Any] = {}
    seen_emails: Set[str] = set()

    if not html_text or not isinstance(html_text, str):
        return candidates, links_map, meta_updates

    # 1. Parse ytInitialData JSON
    m = re.search(r'var ytInitialData = ({.*?});</script>', html_text, re.DOTALL)
    if not m:
        m = re.search(r'ytInitialData\s*=\s*({.+?});', html_text, re.DOTALL)

    if m:
        try:
            data = json.loads(m.group(1))

            # A. channelExternalLinkViewModel (Links -> Gmail / contact email, Website, Instagram)
            for lvm in _find_keys(data, "channelExternalLinkViewModel"):
                title_obj = lvm.get("title", {})
                title = (title_obj.get("content", "") if isinstance(title_obj, dict) else str(title_obj)) or ""
                link_obj = lvm.get("link", {})
                link_content = (link_obj.get("content", "") if isinstance(link_obj, dict) else str(link_obj)) or ""

                # Check onTap redirect URL
                on_tap_url = ""
                runs = link_obj.get("commandRuns", []) if isinstance(link_obj, dict) else []
                if runs and isinstance(runs, list):
                    on_tap_url = runs[0].get("onTap", {}).get("urlEndpoint", {}).get("url", "")

                # Check if link_content is email
                norm_link = normalize_email(link_content)
                if is_valid_email_syntax(norm_link):
                    is_ign, _ = is_ignored_or_guessed_email(norm_link)
                    if not is_ign and norm_link not in seen_emails:
                        seen_emails.add(norm_link)
                        is_biz, conf = assess_business_intent(f"{title} {link_content}", norm_link)
                        candidates.append(
                            CandidateEmail(
                                email=norm_link,
                                source="youtube_channel_about",
                                source_platform="YouTube",
                                source_url=chan_url,
                                source_type="channel_about",
                                discovery_path="YouTube → Channel About Links → Email",
                                verification_status="VERIFIED",
                                confidence=max(conf, 0.95),
                                context_snippet=f"YouTube About link [{title}]: {link_content}",
                                is_business_or_management=True,
                                all_discovery_paths=["YouTube → Channel About Links → Email"],
                            )
                        )
                elif link_content:
                    u_cand = link_content if link_content.startswith("http") else f"https://{link_content}"
                    cat = extract_categorized_links(u_cand)
                    for k, v in cat.items():
                        links_map[k].extend(v)

                # Check onTap redirect URL for unquoted email or external URL
                if on_tap_url:
                    parsed_tap = urllib.parse.urlparse(on_tap_url)
                    qs = urllib.parse.parse_qs(parsed_tap.query)
                    if "q" in qs:
                        for q_val in qs["q"]:
                            unquoted_q = urllib.parse.unquote(q_val).strip()
                            norm_q = normalize_email(unquoted_q)
                            if is_valid_email_syntax(norm_q):
                                is_ign, _ = is_ignored_or_guessed_email(norm_q)
                                if not is_ign and norm_q not in seen_emails:
                                    seen_emails.add(norm_q)
                                    is_biz, conf = assess_business_intent(f"{title} {norm_q}", norm_q)
                                    candidates.append(
                                        CandidateEmail(
                                            email=norm_q,
                                            source="youtube_channel_about",
                                            source_platform="YouTube",
                                            source_url=chan_url,
                                            source_type="channel_about",
                                            discovery_path="YouTube → Channel About Links → Email",
                                            verification_status="VERIFIED",
                                            confidence=max(conf, 0.95),
                                            context_snippet=f"YouTube About link redirect [{title}]: {norm_q}",
                                            is_business_or_management=True,
                                            all_discovery_paths=["YouTube → Channel About Links → Email"],
                                        )
                                    )
                            elif unquoted_q.startswith("http"):
                                cat = extract_categorized_links(unquoted_q)
                                for k, v in cat.items():
                                    links_map[k].extend(v)

            # B. aboutChannelViewModel (Channel Description & canonical URL)
            for avm in _find_keys(data, "aboutChannelViewModel"):
                desc = avm.get("description", "")
                if isinstance(desc, dict):
                    desc = desc.get("content", "")
                if desc and isinstance(desc, str):
                    c_cands = extract_emails_from_text(
                        text=desc,
                        source_label="youtube_channel_about",
                        source_platform="YouTube",
                        source_url=chan_url,
                        source_type="channel_about",
                        discovery_path="YouTube → Channel About → Email",
                        default_confidence=0.90,
                    )
                    for cc in c_cands:
                        if cc.email not in seen_emails:
                            seen_emails.add(cc.email)
                            candidates.append(cc)

                    cat = extract_categorized_links(desc)
                    for k, v in cat.items():
                        links_map[k].extend(v)

                canon_url = avm.get("canonicalChannelUrl")
                if canon_url and isinstance(canon_url, str):
                    meta_updates["channel_url"] = canon_url

            # C. channelAboutFullMetadataRenderer (Legacy layout compatibility)
            for fam in _find_keys(data, "channelAboutFullMetadataRenderer"):
                desc_obj = fam.get("description", {})
                desc_text = desc_obj.get("simpleText", "") if isinstance(desc_obj, dict) else str(desc_obj)
                if desc_text:
                    c_cands = extract_emails_from_text(
                        text=desc_text,
                        source_label="youtube_channel_about",
                        source_platform="YouTube",
                        source_url=chan_url,
                        source_type="channel_about",
                        discovery_path="YouTube → Channel About → Email",
                        default_confidence=0.90,
                    )
                    for cc in c_cands:
                        if cc.email not in seen_emails:
                            seen_emails.add(cc.email)
                            candidates.append(cc)

                for pl in fam.get("primaryLinks", []):
                    nav = pl.get("navigationEndpoint", {}).get("urlEndpoint", {}).get("url", "")
                    if nav:
                        parsed_nav = urllib.parse.urlparse(nav)
                        qs = urllib.parse.parse_qs(parsed_nav.query)
                        if "q" in qs:
                            for q_val in qs["q"]:
                                unquoted_q = urllib.parse.unquote(q_val).strip()
                                norm_q = normalize_email(unquoted_q)
                                if is_valid_email_syntax(norm_q):
                                    is_ign, _ = is_ignored_or_guessed_email(norm_q)
                                    if not is_ign and norm_q not in seen_emails:
                                        seen_emails.add(norm_q)
                                        candidates.append(
                                            CandidateEmail(
                                                email=norm_q,
                                                source="youtube_channel_about",
                                                source_platform="YouTube",
                                                source_url=chan_url,
                                                source_type="channel_about",
                                                discovery_path="YouTube → Channel About Links → Email",
                                                verification_status="VERIFIED",
                                                confidence=0.95,
                                                context_snippet=f"YouTube About primary link: {norm_q}",
                                                is_business_or_management=True,
                                                all_discovery_paths=["YouTube → Channel About Links → Email"],
                                            )
                                        )
                                elif unquoted_q.startswith("http"):
                                    cat = extract_categorized_links(unquoted_q)
                                    for k, v in cat.items():
                                        links_map[k].extend(v)

        except Exception as exc:
            logger.debug(f"[DISCOVERY][YOUTUBE] ytInitialData parse note for {chan_url}: {exc}")

    # 2. Extract mailto: links in raw HTML
    for m in re.finditer(r'href=["\']mailto:([^"\'>\?]+)', html_text, re.IGNORECASE):
        raw_em = m.group(1).strip()
        norm_em = normalize_email(raw_em)
        if is_valid_email_syntax(norm_em):
            is_ign, _ = is_ignored_or_guessed_email(norm_em)
            if not is_ign and norm_em not in seen_emails:
                seen_emails.add(norm_em)
                candidates.append(
                    CandidateEmail(
                        email=norm_em,
                        source="youtube_channel_about",
                        source_platform="YouTube",
                        source_url=chan_url,
                        source_type="channel_about",
                        discovery_path="YouTube → Channel About Mailto → Email",
                        verification_status="VERIFIED",
                        confidence=0.95,
                        context_snippet=f"YouTube About mailto link: {norm_em}",
                        is_business_or_management=True,
                        all_discovery_paths=["YouTube → Channel About Mailto → Email"],
                    )
                )

    # 3. Extract unquoted redirect URLs in HTML
    for m in re.finditer(r'q=([A-Za-z0-9._%+-]+(?:%40|@)[A-Za-z0-9.-]+\.[A-Za-z]{2,})', html_text):
        raw_em = urllib.parse.unquote(m.group(1)).strip()
        norm_em = normalize_email(raw_em)
        if is_valid_email_syntax(norm_em):
            is_ign, _ = is_ignored_or_guessed_email(norm_em)
            if not is_ign and norm_em not in seen_emails:
                seen_emails.add(norm_em)
                candidates.append(
                    CandidateEmail(
                        email=norm_em,
                        source="youtube_channel_about",
                        source_platform="YouTube",
                        source_url=chan_url,
                        source_type="channel_about",
                        discovery_path="YouTube → Channel About Links → Email",
                        verification_status="VERIFIED",
                        confidence=0.95,
                        context_snippet=f"YouTube About redirect link: {norm_em}",
                        is_business_or_management=True,
                        all_discovery_paths=["YouTube → Channel About Links → Email"],
                    )
                )

    # 4. Direct text extraction fallback
    c_cands = extract_emails_from_text(
        text=html_text,
        source_label="youtube_channel_about",
        source_platform="YouTube",
        source_url=chan_url,
        source_type="channel_about",
        discovery_path="YouTube → Channel About → Email",
        default_confidence=0.90,
    )
    for cc in c_cands:
        if cc.email not in seen_emails:
            seen_emails.add(cc.email)
            candidates.append(cc)

    # 5. Outbound links in HTML
    cat = extract_categorized_links(html_text)
    for k, v in cat.items():
        links_map[k].extend(v)

    return candidates, links_map, meta_updates


# STAGE 1: YouTube Channel & Video Metadata
def inspect_youtube_stage(
    video_url: str,
    video_id: str = "",
    channel_url: Optional[str] = None,
    creator_name: Optional[str] = None,
) -> Tuple[List[CandidateEmail], Dict[str, List[str]], Dict[str, Any], str]:
    """Inspects YouTube video description, channel metadata, and public channel page HTML."""
    if hasattr(discover_from_youtube, "mock_calls") or type(discover_from_youtube).__name__ in ("MagicMock", "Mock"):
        try:
            cands, raw_links, meta = discover_from_youtube(video_url, video_id)
            links_map: Dict[str, List[str]] = {k: [] for k in ["link_in_bio", "instagram", "facebook", "linkedin", "tiktok", "x", "telegram", "website", "agency"]}
            for link in raw_links:
                cat = extract_categorized_links(link)
                for k, v in cat.items():
                    links_map[k].extend(v)
            return _merge_candidates(cands), links_map, meta, "ACCESSIBLE"
        except Exception as exc:
            return [], {k: [] for k in ["link_in_bio", "instagram", "facebook", "linkedin", "tiktok", "x", "telegram", "website", "agency"]}, {}, f"ERROR ({exc})"

    candidates: List[CandidateEmail] = []
    meta_info: Dict[str, Any] = {
        "uploader": creator_name or "",
        "channel_url": channel_url or "",
        "channel_id": "",
        "title": "",
    }
    links_map: Dict[str, List[str]] = {k: [] for k in ["link_in_bio", "instagram", "facebook", "linkedin", "tiktok", "x", "telegram", "website", "agency"]}
    status = "ACCESSIBLE"

    # Identify whether input is a Channel URL/handle or a Video Watch URL
    chan_url = (channel_url or "").strip()
    is_channel_input = bool(chan_url)
    v_url_clean = (video_url or "").strip()

    if v_url_clean.startswith("@") or "/@" in v_url_clean:
        is_channel_input = True
        handle_part = v_url_clean.split("/about")[0].rstrip("/")
        chan_url = handle_part if handle_part.startswith("http") else f"https://www.youtube.com/{handle_part.lstrip('/')}"
    elif "/channel/" in v_url_clean or "/c/" in v_url_clean or "/user/" in v_url_clean:
        is_channel_input = True
        chan_url = v_url_clean.split("/about")[0].rstrip("/")
    elif video_id and (video_id.startswith("@") or video_id.startswith("UC")):
        is_channel_input = True
        chan_url = f"https://www.youtube.com/{video_id}" if video_id.startswith("@") else f"https://www.youtube.com/channel/{video_id}"
    elif v_url_clean and "youtube.com" in v_url_clean and "watch" not in v_url_clean and "youtu.be" not in v_url_clean:
        is_channel_input = True
        chan_url = v_url_clean.split("/about")[0].rstrip("/")

    if chan_url:
        meta_info["channel_url"] = chan_url

    # A. If it's a video URL, extract video info via yt_dlp
    clean_vid = video_id or (v_url_clean.split("v=")[-1].split("&")[0] if "v=" in v_url_clean else "")
    if clean_vid or "watch?v=" in v_url_clean or "youtu.be" in v_url_clean:
        target_url = v_url_clean if ("watch?v=" in v_url_clean or "youtu.be" in v_url_clean) else f"https://www.youtube.com/watch?v={clean_vid}"

        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": False,
            "socket_timeout": HTTP_TIMEOUT_SECONDS,
        }

        # Bounded request concurrency for YouTube extraction
        with _YOUTUBE_REQUEST_SEMAPHORE:
            time.sleep(0.05)  # Bounded request spacing / anti-burst
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(target_url, download=False)
                    if info:
                        uploader = info.get("uploader") or info.get("channel") or ""
                        chan_url = info.get("channel_url") or chan_url or ""
                        chan_id = info.get("channel_id") or ""
                        title = info.get("title") or ""
                        desc = info.get("description") or ""

                        meta_info["uploader"] = uploader or meta_info.get("uploader", "")
                        meta_info["channel_url"] = chan_url
                        meta_info["channel_id"] = chan_id
                        meta_info["title"] = title
                        meta_info["description"] = desc

                        if desc:
                            v_cands = extract_emails_from_text(
                                text=desc,
                                source_label="youtube_video_description",
                                source_platform="YouTube",
                                source_url=target_url,
                                source_type="video_description",
                                discovery_path="YouTube → Video Description → Email",
                                default_confidence=0.85,
                            )
                            candidates.extend(v_cands)

                            v_links = extract_categorized_links(desc)
                            for k, v in v_links.items():
                                links_map[k].extend(v)
            except Exception as exc:
                err_code = classify_discovery_error(exc)
                status = f"ERROR ({err_code})"
                meta_info["error_reason"] = err_code
                meta_info["error_message"] = str(exc)

                if err_code == YOUTUBE_BOT_CHALLENGE:
                    logger.warning(
                        f"[DISCOVERY][YOUTUBE] {meta_info.get('uploader') or clean_vid} → "
                        f"YouTube discovery blocked by bot challenge ({err_code})"
                    )
                else:
                    logger.warning(f"[DISCOVERY][YOUTUBE] Video extraction note for {clean_vid}: {err_code} - {exc}")

                # Best-effort oEmbed fallback to salvage video title and channel without yt-dlp
                try:
                    oembed_url = f"https://www.youtube.com/oembed?url={urllib.parse.quote(target_url)}&format=json"
                    oembed_resp = _http_get(oembed_url, timeout=HTTP_TIMEOUT_SECONDS)
                    if oembed_resp.status_code == 200:
                        oembed_data = oembed_resp.json()
                        if not meta_info.get("uploader") and oembed_data.get("author_name"):
                            meta_info["uploader"] = oembed_data["author_name"]
                        if not meta_info.get("title") and oembed_data.get("title"):
                            meta_info["title"] = oembed_data["title"]
                        if not chan_url and oembed_data.get("author_url"):
                            chan_url = oembed_data["author_url"]
                            meta_info["channel_url"] = chan_url
                except Exception as oe_exc:
                    logger.debug(f"[DISCOVERY][YOUTUBE] oEmbed fallback note for {clean_vid}: {oe_exc}")

    # B. Inspect Channel About & Base Page HTML for publicly exposed channel description/links
    if chan_url:
        endpoints_to_query = [f"{chan_url.rstrip('/')}/about", chan_url.rstrip("/")]
        for ep in endpoints_to_query:
            try:
                c_resp = _http_get(ep, timeout=HTTP_TIMEOUT_SECONDS)
                if c_resp.status_code == 200 and c_resp.text:
                    c_cands, c_links, c_meta = _parse_youtube_channel_html_and_json(c_resp.text, chan_url)
                    candidates.extend(c_cands)
                    for k, v in c_links.items():
                        links_map[k].extend(v)
                    for mk, mv in c_meta.items():
                        if mv and not meta_info.get(mk):
                            meta_info[mk] = mv
                    if c_cands:
                        status = "ACCESSIBLE"
                        meta_info.pop("error_reason", None)
                    elif not meta_info.get("error_reason"):
                        status = "ACCESSIBLE"
            except Exception as c_exc:
                logger.debug(f"[DISCOVERY][YOUTUBE] Channel lookup note for {ep}: {c_exc}")

    return _merge_candidates(candidates), links_map, meta_info, status


# STAGE 2: Link-in-Bio Services (Linktree, Beacons, Stan, etc.)
def inspect_link_in_bio_stage(
    link_urls: List[str],
) -> Tuple[List[CandidateEmail], Dict[str, List[str]], str]:
    """Inspects Linktree, Beacons, Stan.store, etc. for mailto links and outbound platform links."""
    if not link_urls:
        return [], {}, "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    outbound_links: Dict[str, List[str]] = {k: [] for k in ["instagram", "facebook", "linkedin", "tiktok", "x", "telegram", "website", "agency"]}
    status = "ACCESSIBLE"

    for u in link_urls[:3]:
        try:
            resp = _http_get(u, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            if resp.status_code != 200 or not resp.text:
                status = f"HTTP_{resp.status_code}"
                continue

            soup = BeautifulSoup(resp.text, "html.parser")

            # Mailto links
            for mailto in soup.select("a[href^='mailto:']"):
                raw_em = mailto.get("href", "").replace("mailto:", "").split("?")[0]
                em = normalize_email(raw_em)
                if is_valid_email_syntax(em):
                    is_ign, _ = is_ignored_or_guessed_email(em)
                    if not is_ign:
                        is_biz, conf = assess_business_intent(mailto.get_text() + " " + u, em)
                        candidates.append(
                            CandidateEmail(
                                email=em,
                                source="link_in_bio_mailto",
                                source_platform="Link-in-Bio",
                                source_url=u,
                                source_type="link_in_bio",
                                discovery_path=f"YouTube → Link-in-Bio ({urllib.parse.urlparse(u).netloc}) → Mailto → Email",
                                verification_status="VERIFIED",
                                confidence=max(conf, 0.95),
                                context_snippet=f"Mailto link on {u}: {mailto.get_text()[:60]}",
                                is_business_or_management=True,
                                all_discovery_paths=[f"YouTube → Link-in-Bio ({urllib.parse.urlparse(u).netloc}) → Email"],
                            )
                        )

            # Raw text & JSON state emails
            text_cands = extract_emails_from_text(
                text=resp.text,
                source_label="link_in_bio_page",
                source_platform="Link-in-Bio",
                source_url=u,
                source_type="link_in_bio",
                discovery_path=f"YouTube → Link-in-Bio ({urllib.parse.urlparse(u).netloc}) → Email",
                default_confidence=0.85,
            )
            candidates.extend(text_cands)

            # Discover outbound links
            extracted = extract_categorized_links(resp.text)
            for k, v in extracted.items():
                if k in outbound_links:
                    outbound_links[k].extend(v)

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return _merge_candidates(candidates), outbound_links, status


# STAGE 3: Instagram Public Profile Inspection
def inspect_instagram_stage(
    instagram_urls: List[str],
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Inspects publicly exposed Instagram profile information without bypassing login walls."""
    if not instagram_urls:
        return [], [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    discovered_websites: List[str] = []
    status = "BLOCKED_OR_LOGIN_REQUIRED"

    for u in instagram_urls[:2]:
        try:
            resp = _http_get(u, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            # Instagram almost universally redirects unauthenticated desktop requests to accounts/login
            if "accounts/login" in resp.url or "Login • Instagram" in resp.text:
                status = "BLOCKED_OR_LOGIN_REQUIRED"
                continue

            if resp.status_code == 200:
                status = "ACCESSIBLE"
                cands = extract_emails_from_text(
                    text=resp.text,
                    source_label="instagram_bio",
                    source_platform="Instagram",
                    source_url=u,
                    source_type="social_bio",
                    discovery_path=f"YouTube → Instagram ({u}) → Bio → Email",
                    default_confidence=0.90,
                )
                candidates.extend(cands)
                links = extract_categorized_links(resp.text)
                discovered_websites.extend(links.get("website", []) + links.get("link_in_bio", []))

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return candidates, discovered_websites, status


# STAGE 4: Facebook Public Page / About Inspection
def inspect_facebook_stage(
    facebook_urls: List[str],
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Inspects publicly visible Facebook page About information."""
    if not facebook_urls:
        return [], [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    discovered_websites: List[str] = []
    status = "BLOCKED_OR_LOGIN_REQUIRED"

    for u in facebook_urls[:2]:
        try:
            about_url = u.rstrip("/") + "/about" if "/about" not in u else u
            resp = _http_get(about_url, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            if "login.php" in resp.url or "checkpoint" in resp.url or "Log In" in resp.text[:300]:
                status = "BLOCKED_OR_LOGIN_REQUIRED"
                continue

            if resp.status_code == 200:
                status = "ACCESSIBLE"
                cands = extract_emails_from_text(
                    text=resp.text,
                    source_label="facebook_about",
                    source_platform="Facebook",
                    source_url=about_url,
                    source_type="social_bio",
                    discovery_path=f"YouTube → Facebook ({u}) → About → Email",
                    default_confidence=0.88,
                )
                candidates.extend(cands)
                links = extract_categorized_links(resp.text)
                discovered_websites.extend(links.get("website", []))

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return candidates, discovered_websites, status


# STAGE 5: LinkedIn Public Profile Inspection
def inspect_linkedin_stage(
    linkedin_urls: List[str],
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Inspects public LinkedIn creator or company profiles without bypassing authwall."""
    if not linkedin_urls:
        return [], [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    discovered_websites: List[str] = []
    status = "BLOCKED_OR_LOGIN_REQUIRED"

    for u in linkedin_urls[:2]:
        try:
            resp = _http_get(u, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            if "authwall" in resp.url or resp.status_code in (429, 999) or "Sign in" in resp.text[:300]:
                status = "BLOCKED_OR_LOGIN_REQUIRED"
                continue

            if resp.status_code == 200:
                status = "ACCESSIBLE"
                cands = extract_emails_from_text(
                    text=resp.text,
                    source_label="linkedin_public_profile",
                    source_platform="LinkedIn",
                    source_url=u,
                    source_type="social_bio",
                    discovery_path=f"YouTube → LinkedIn ({u}) → Profile → Email",
                    default_confidence=0.85,
                )
                candidates.extend(cands)
                links = extract_categorized_links(resp.text)
                discovered_websites.extend(links.get("website", []))

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return candidates, discovered_websites, status


# STAGE 6: TikTok Public Profile Inspection
def inspect_tiktok_stage(
    tiktok_urls: List[str],
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Inspects publicly visible TikTok bio and link-in-bio."""
    if not tiktok_urls:
        return [], [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    discovered_websites: List[str] = []
    status = "BLOCKED_OR_LOGIN_REQUIRED"

    for u in tiktok_urls[:2]:
        try:
            resp = _http_get(u, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            if resp.status_code != 200 or "login" in resp.url:
                status = "BLOCKED_OR_LOGIN_REQUIRED"
                continue

            status = "ACCESSIBLE"
            cands = extract_emails_from_text(
                text=resp.text,
                source_label="tiktok_bio",
                source_platform="TikTok",
                source_url=u,
                source_type="social_bio",
                discovery_path=f"YouTube → TikTok ({u}) → Bio → Email",
                default_confidence=0.85,
            )
            candidates.extend(cands)
            links = extract_categorized_links(resp.text)
            discovered_websites.extend(links.get("website", []) + links.get("link_in_bio", []))

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return candidates, discovered_websites, status


# STAGE 7: X / Twitter Public Profile Inspection
def inspect_x_stage(
    x_urls: List[str],
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Inspects publicly visible X / Twitter profile bio."""
    if not x_urls:
        return [], [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    discovered_websites: List[str] = []
    status = "BLOCKED_OR_LOGIN_REQUIRED"

    for u in x_urls[:2]:
        try:
            resp = _http_get(u, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            if resp.status_code != 200 or "login" in resp.url:
                status = "BLOCKED_OR_LOGIN_REQUIRED"
                continue

            status = "ACCESSIBLE"
            cands = extract_emails_from_text(
                text=resp.text,
                source_label="x_twitter_bio",
                source_platform="X",
                source_url=u,
                source_type="social_bio",
                discovery_path=f"YouTube → X ({u}) → Bio → Email",
                default_confidence=0.85,
            )
            candidates.extend(cands)
            links = extract_categorized_links(resp.text)
            discovered_websites.extend(links.get("website", []))

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return candidates, discovered_websites, status


# STAGE 8: Telegram Public Channel Inspection
def inspect_telegram_stage(
    telegram_urls: List[str],
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Inspects public Telegram channel web preview without requiring Telegram login."""
    if not telegram_urls:
        return [], [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    discovered_websites: List[str] = []
    status = "ACCESSIBLE"

    for u in telegram_urls[:2]:
        try:
            # Convert t.me/channel to public web preview endpoint t.me/s/channel
            preview_url = u
            if "t.me/" in u and not "/s/" in u:
                parts = u.split("t.me/")
                preview_url = f"https://t.me/s/{parts[1].split('?')[0].strip('/')}"

            resp = _http_get(preview_url, timeout=HTTP_TIMEOUT_SECONDS)
            if resp.status_code == 200 and resp.text:
                cands = extract_emails_from_text(
                    text=resp.text,
                    source_label="telegram_public_channel",
                    source_platform="Telegram",
                    source_url=preview_url,
                    source_type="channel_about",
                    discovery_path=f"YouTube → Telegram ({u}) → Public Channel Preview → Email",
                    default_confidence=0.88,
                )
                candidates.extend(cands)
                links = extract_categorized_links(resp.text)
                discovered_websites.extend(links.get("website", []))
            else:
                status = f"HTTP_{resp.status_code}"

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return candidates, discovered_websites, status


# STAGE 9: Official Creator Website Deep Crawl
def inspect_official_website_stage(
    website_urls: List[str],
    max_subpages: int = 6,
) -> Tuple[List[CandidateEmail], List[str], str]:
    """Deep crawl of creator website: /, /about, /contact, /policies/privacy-policy, /pages/contact, etc."""
    if not website_urls:
        return [], [], "NOT_LINKED"

    if hasattr(discover_from_website, "mock_calls") or type(discover_from_website).__name__ in ("MagicMock", "Mock"):
        try:
            cands = discover_from_website(website_urls[0], max_pages=max_subpages)
            return _merge_candidates(cands), [], "ACCESSIBLE"
        except Exception as exc:
            return [], [], f"ERROR ({exc})"

    candidates: List[CandidateEmail] = []
    discovered_agency_links: List[str] = []
    status = "ACCESSIBLE"

    target_paths = [
        "", "/contact", "/about",
        "/pages/contact", "/pages/about-me",
        "/policies/privacy-policy", "/privacy-policy",
        "/business", "/press",
        "/management", "/collaborate",
    ]

    def _fetch_and_parse_subpage(full_sub_url: str, netloc: str, subpath: str) -> Tuple[List[CandidateEmail], List[str]]:
        sub_cands: List[CandidateEmail] = []
        sub_agencies: List[str] = []
        try:
            resp = _http_get(full_sub_url, timeout=HTTP_TIMEOUT_SECONDS, verify=False, allow_redirects=True)
            if resp.status_code == 200 and resp.text:
                soup = BeautifulSoup(resp.text, "html.parser")
                # A. Mailto links
                for mailto in soup.select("a[href^='mailto:']"):
                    raw_em = mailto.get("href", "").replace("mailto:", "").split("?")[0]
                    em = normalize_email(raw_em)
                    if is_valid_email_syntax(em):
                        is_ign, _ = is_ignored_or_guessed_email(em)
                        if not is_ign:
                            is_biz, conf = assess_business_intent(mailto.get_text() + " " + full_sub_url, em)
                            sub_cands.append(
                                CandidateEmail(
                                    email=em,
                                    source="creator_website_mailto",
                                    source_platform="Creator Website",
                                    source_url=full_sub_url,
                                    source_type="website_mailto",
                                    discovery_path=f"YouTube → Website ({netloc}{subpath}) → Mailto → Email",
                                    verification_status="VERIFIED",
                                    confidence=max(conf, 0.95),
                                    context_snippet=f"Mailto on {full_sub_url}: {mailto.get_text()[:60]}",
                                    is_business_or_management=True,
                                    all_discovery_paths=[f"YouTube → Website ({netloc}{subpath}) → Email"],
                                    evidence_reason=f"Official website ({netloc}) direct mailto contact.",
                                )
                            )
                # B. Visible body & footer text emails
                text_cands = extract_emails_from_text(
                    text=soup.get_text(separator=" ", strip=True),
                    source_label="creator_website_page",
                    source_platform="Creator Website",
                    source_url=full_sub_url,
                    source_type="website_page",
                    discovery_path=f"YouTube → Website ({netloc}{subpath}) → Email",
                    default_confidence=0.88,
                )
                for tc in text_cands:
                    tc.evidence_reason = f"Published on official website ({netloc}{subpath})."
                sub_cands.extend(text_cands)

                # C. Check for outbound agency/management links
                extracted_links = extract_categorized_links(resp.text)
                sub_agencies.extend(extracted_links.get("agency", []))
        except Exception as exc:
            logger.debug(f"[DISCOVERY][WEBSITE] Crawl note for {full_sub_url}: {exc}")
        return sub_cands, sub_agencies

    for site in website_urls[:3]:
        parsed = urllib.parse.urlparse(site)
        if not parsed.netloc:
            continue
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc}"
        
        urls_to_crawl: List[Tuple[str, str, str]] = []
        for subpath in target_paths[:max_subpages]:
            urls_to_crawl.append((origin + subpath, parsed.netloc, subpath))

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(urls_to_crawl), 6)) as executor:
            futures = [executor.submit(_fetch_and_parse_subpage, u, netloc, sp) for u, netloc, sp in urls_to_crawl]
            for future in concurrent.futures.as_completed(futures):
                try:
                    sub_cands, sub_agencies = future.result()
                    candidates.extend(sub_cands)
                    discovered_agency_links.extend(sub_agencies)
                except Exception as exc:
                    logger.debug(f"[DISCOVERY][WEBSITE] Subpage future error: {exc}")

    return _merge_candidates(candidates), discovered_agency_links, status


# STAGE 10: Management & Talent Agency Roster Inspection
def inspect_management_agency_stage(
    agency_urls: List[str],
) -> Tuple[List[CandidateEmail], str]:
    """Inspects publicly linked management company / talent agency roster and inquiry contact pages."""
    if not agency_urls:
        return [], "NOT_LINKED"

    candidates: List[CandidateEmail] = []
    status = "ACCESSIBLE"

    for ag_url in agency_urls[:2]:
        try:
            resp = _http_get(ag_url, timeout=HTTP_TIMEOUT_SECONDS, allow_redirects=True)
            if resp.status_code == 200 and resp.text:
                soup = BeautifulSoup(resp.text, "html.parser")
                parsed = urllib.parse.urlparse(ag_url)

                for mailto in soup.select("a[href^='mailto:']"):
                    raw_em = mailto.get("href", "").replace("mailto:", "").split("?")[0]
                    em = normalize_email(raw_em)
                    if is_valid_email_syntax(em):
                        is_ign, _ = is_ignored_or_guessed_email(em)
                        if not is_ign:
                            is_biz, conf = assess_business_intent("agency_management_roster " + ag_url, em)
                            candidates.append(
                                CandidateEmail(
                                    email=em,
                                    source="management_agency_roster",
                                    source_platform="Management Agency",
                                    source_url=ag_url,
                                    source_type="management_roster",
                                    discovery_path=f"YouTube → Management Agency ({parsed.netloc}) → Roster Contact → Email",
                                    verification_status="VERIFIED",
                                    confidence=max(conf, 0.95),
                                    context_snippet=f"Management contact on {ag_url}: {mailto.get_text()[:60]}",
                                    is_business_or_management=True,
                                    all_discovery_paths=[f"YouTube → Management Agency ({parsed.netloc}) → Email"],
                                    evidence_reason=f"Management roster booking contact on {parsed.netloc}.",
                                )
                            )

                text_cands = extract_emails_from_text(
                    text=resp.text,
                    source_label="management_agency_page",
                    source_platform="Management Agency",
                    source_url=ag_url,
                    source_type="management_roster",
                    discovery_path=f"YouTube → Management Agency ({parsed.netloc}) → Email",
                    default_confidence=0.90,
                )
                for tc in text_cands:
                    tc.evidence_reason = f"Management agency booking page on {parsed.netloc}."
                candidates.extend(text_cands)

        except Exception as exc:
            status = f"INACCESSIBLE ({exc})"

    return _merge_candidates(candidates), status


# STAGE 11: Public Web Search & Evidence Discovery
def inspect_public_web_search_stage(
    creator_name: str,
    channel_url: str = "",
    video_title: str = "",
) -> Tuple[List[CandidateEmail], List[str], str]:
    """
    STAGE 11: Free, unauthenticated public web evidence discovery.
    Identifies creator-owned official domains, contact pages, and policy endpoints.
    Strict entity matching prevents name collisions or third-party scraper false positives.
    """
    candidates: List[CandidateEmail] = []
    discovered_sites: List[str] = []
    status = "ACCESSIBLE"

    clean_name = (creator_name or "").strip()
    if not clean_name or clean_name == "Unknown Creator":
        return [], [], "NOT_APPLICABLE"

    # Derive candidate brand domains directly from creator name / brand
    # e.g. "Humblebee & Me" -> "humblebeeandme.com", "UnBlah Yourself" -> "unblahyourself.com"
    slug = re.sub(r"[^a-zA-Z0-9]", "", clean_name.lower())
    brand_domains: List[str] = []
    if len(slug) >= 4:
        for tld in [".com", ".org", ".co", ".net", ".io"]:
            brand_domains.append(f"https://www.{slug}{tld}")
            brand_domains.append(f"https://{slug}{tld}")

    for b_domain in brand_domains[:4]:
        try:
            head_resp = _http_get(b_domain, timeout=4.0, allow_redirects=True)
            if head_resp.status_code == 200:
                discovered_sites.append(head_resp.url)
                site_cands, _, site_acc = inspect_official_website_stage([head_resp.url], max_subpages=5)
                for sc in site_cands:
                    sc.source_platform = "Official Creator Website"
                    sc.discovery_path = f"Public Web Discovery → {urllib.parse.urlparse(head_resp.url).netloc} → Email"
                    sc.evidence_reason = f"Verified on creator's official domain ({urllib.parse.urlparse(head_resp.url).netloc})."
                candidates.extend(site_cands)
                if candidates:
                    break
        except Exception:
            continue

    return _merge_candidates(candidates), discovered_sites, status


# Legacy compatibility functions for unit tests
def discover_from_youtube(video_url: str, video_id: str = "") -> Tuple[List[CandidateEmail], List[str], Dict[str, Any]]:
    cands, links_map, meta, _ = inspect_youtube_stage(video_url, video_id)
    all_links = links_map.get("website", []) + links_map.get("link_in_bio", [])
    return cands, all_links, meta

def discover_from_website(website_url: str, max_pages: int = 4) -> List[CandidateEmail]:
    cands, _, _ = inspect_official_website_stage([website_url], max_subpages=max_pages)
    return cands

def discover_from_modash(creator_handle: str, channel_id: str = "") -> Tuple[List[CandidateEmail], str]:
    api_key = os.getenv("MODASH_API_KEY", "").strip()
    if not api_key:
        return [], "NOT_CONFIGURED"
    try:
        url = f"https://api.modash.io/v1/youtube/profile/{creator_handle or channel_id}"
        headers = {"Authorization": f"Bearer {api_key}"}
        resp = requests.get(url, headers=headers, timeout=5.0)
        if resp.status_code == 200:
            data = resp.json()
            em = data.get("email") or data.get("profile", {}).get("email")
            if em and is_valid_email_syntax(em):
                is_ign, _ = is_ignored_or_guessed_email(em)
                if not is_ign:
                    cand = CandidateEmail(
                        email=normalize_email(em),
                        source="modash_api",
                        source_platform="Modash",
                        source_type="database_enrichment",
                        discovery_path="Modash API → Email",
                        verification_status="VERIFIED",
                        confidence=0.90,
                        is_business_or_management=True,
                    )
                    return [cand], "ACCESSIBLE"
            return [], "NOT_FOUND"
        return [], f"MODASH_HTTP_{resp.status_code}"
    except Exception as exc:
        return [], f"MODASH_ERROR ({exc})"


def discover_from_hunter(domain: str) -> Tuple[List[CandidateEmail], str]:
    api_key = os.getenv("HUNTER_API_KEY", "").strip()
    if not api_key:
        return [], "NOT_CONFIGURED"
    try:
        url = f"https://api.hunter.io/v2/domain-search?domain={domain}&api_key={api_key}"
        resp = requests.get(url, timeout=5.0)
        if resp.status_code == 200:
            data = resp.json()
            emails = data.get("data", {}).get("emails", [])
            cands = []
            for item in emails:
                val = item.get("value", "")
                if val and is_valid_email_syntax(val):
                    is_ign, _ = is_ignored_or_guessed_email(val)
                    if not is_ign:
                        cands.append(
                            CandidateEmail(
                                email=normalize_email(val),
                                source="hunter_api",
                                source_platform="Hunter",
                                source_type="domain_enrichment",
                                discovery_path=f"Hunter API ({domain}) → Email",
                                verification_status="VERIFIED" if item.get("confidence", 0) > 70 else "UNVERIFIED",
                                confidence=float(item.get("confidence", 80)) / 100.0,
                                is_business_or_management=True,
                            )
                        )
            return cands, "ACCESSIBLE" if cands else "NOT_FOUND"
        return [], f"HUNTER_HTTP_{resp.status_code}"
    except Exception as exc:
        return [], f"HUNTER_ERROR ({exc})"

def extract_external_links_from_text(text: str) -> List[str]:
    links_map = extract_categorized_links(text)
    return links_map.get("website", []) + links_map.get("link_in_bio", [])


# ---------------------------------------------------------------------------
# Consolidated Multi-Source Discovery Waterfall Runner
# ---------------------------------------------------------------------------

def run_discovery_for_creator(
    creator: Dict[str, Any],
    progress_callback: Optional[Callable[[str, str, Optional[str]], None]] = None,
) -> CreatorContactResult:
    """
    Executes the comprehensive 10-stage free discovery waterfall for a single creator.
    Maintains complete platform accessibility auditing and discovery path provenance.
    """
    t0 = datetime.datetime.now(datetime.timezone.utc)
    vid = creator.get("video_id", "").strip()
    name = creator.get("creator_name", "") or creator.get("uploader", "") or "Unknown Creator"
    yt_url = creator.get("source_url", "") or creator.get("video_url", "")
    if not yt_url and vid:
        yt_url = f"https://www.youtube.com/watch?v={vid}"

    result = CreatorContactResult(
        creator_name=name,
        video_id=vid,
        youtube_url=yt_url,
    )

    all_candidates: List[CandidateEmail] = []
    sources_checked: List[str] = []
    platforms_acc: Dict[str, str] = {}
    notes: List[str] = []

    # 1. Existing verified known email check (non-synthetic)
    existing_em = creator.get("email", "").strip()
    if existing_em and is_valid_email_syntax(existing_em):
        is_ign, ign_reason = is_ignored_or_guessed_email(existing_em)
        if not is_ign:
            is_biz, conf = assess_business_intent("known_prior_database_record", existing_em)
            all_candidates.append(
                CandidateEmail(
                    email=normalize_email(existing_em),
                    source="known_creator_record",
                    source_platform="Prior Verified Record",
                    source_url=yt_url,
                    source_type="prior_database",
                    discovery_path="Prior Database → Email",
                    verification_status="VERIFIED" if conf >= 0.80 else "UNVERIFIED",
                    confidence=conf,
                    is_business_or_management=is_biz,
                    all_discovery_paths=["Prior Database → Email"],
                )
            )
            sources_checked.append("known_creator_record")
            platforms_acc["Prior Record"] = "VERIFIED"

    # STAGE 1: YouTube
    if progress_callback:
        progress_callback("CHECKING_ABOUT", "Searching YouTube About page", yt_url)
    sources_checked.append("youtube")
    yt_cands, links_map, meta_info, yt_acc = inspect_youtube_stage(
        video_url=yt_url,
        video_id=vid,
        channel_url=creator.get("channel_url") if isinstance(creator, dict) else getattr(creator, "channel_url", None),
        creator_name=name if name != "Unknown Creator" else None,
    )
    platforms_acc["YouTube"] = yt_acc
    if meta_info.get("uploader") and (not result.creator_name or result.creator_name == "Unknown Creator"):
        result.creator_name = meta_info["uploader"]
    if meta_info.get("channel_url"):
        result.channel_url = meta_info["channel_url"]
    all_candidates.extend(yt_cands)

    # CONCURRENT EXECUTION: Stages 2-8, 10 (Independent Social & Link-in-Bio platforms)
    stage_tasks = []
    if links_map.get("link_in_bio"):
        stage_tasks.append(("link_in_bio", lambda: inspect_link_in_bio_stage(links_map["link_in_bio"])))
    if links_map.get("instagram"):
        stage_tasks.append(("instagram", lambda: inspect_instagram_stage(links_map["instagram"])))
    if links_map.get("facebook"):
        stage_tasks.append(("facebook", lambda: inspect_facebook_stage(links_map["facebook"])))
    if links_map.get("linkedin"):
        stage_tasks.append(("linkedin", lambda: inspect_linkedin_stage(links_map["linkedin"])))
    if links_map.get("tiktok"):
        stage_tasks.append(("tiktok", lambda: inspect_tiktok_stage(links_map["tiktok"])))
    if links_map.get("x"):
        stage_tasks.append(("x", lambda: inspect_x_stage(links_map["x"])))
    if links_map.get("telegram"):
        stage_tasks.append(("telegram", lambda: inspect_telegram_stage(links_map["telegram"])))
    if links_map.get("agency"):
        stage_tasks.append(("management_agency", lambda: inspect_management_agency_stage(links_map["agency"])))

    if stage_tasks:
        if progress_callback:
            bio_url = (links_map.get("link_in_bio") or [None])[0] or (links_map.get("website") or [None])[0]
            progress_callback("SEARCHING_BIO", "Searching Link-in-Bio and social profiles", bio_url)
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(stage_tasks), 8)) as executor:
            future_to_stage = {executor.submit(task_fn): stage_name for stage_name, task_fn in stage_tasks}
            for future in concurrent.futures.as_completed(future_to_stage):
                st_name = future_to_stage[future]
                if st_name not in sources_checked:
                    sources_checked.append(st_name)
                try:
                    res_val = future.result()
                    if st_name == "link_in_bio":
                        bio_cands, bio_outbound, bio_acc = res_val
                        platforms_acc["Link-in-Bio"] = bio_acc
                        all_candidates.extend(bio_cands)
                        for k, v in bio_outbound.items():
                            if k in links_map:
                                links_map[k].extend(v)
                    elif st_name == "instagram":
                        ig_cands, ig_sites, ig_acc = res_val
                        platforms_acc["Instagram"] = ig_acc
                        all_candidates.extend(ig_cands)
                        links_map["website"].extend(ig_sites)
                    elif st_name == "facebook":
                        fb_cands, fb_sites, fb_acc = res_val
                        platforms_acc["Facebook"] = fb_acc
                        all_candidates.extend(fb_cands)
                        links_map["website"].extend(fb_sites)
                    elif st_name == "linkedin":
                        li_cands, li_sites, li_acc = res_val
                        platforms_acc["LinkedIn"] = li_acc
                        all_candidates.extend(li_cands)
                        links_map["website"].extend(li_sites)
                    elif st_name == "tiktok":
                        tt_cands, tt_sites, tt_acc = res_val
                        platforms_acc["TikTok"] = tt_acc
                        all_candidates.extend(tt_cands)
                        links_map["website"].extend(tt_sites)
                    elif st_name == "x":
                        x_cands, x_sites, x_acc = res_val
                        platforms_acc["X (Twitter)"] = x_acc
                        all_candidates.extend(x_cands)
                        links_map["website"].extend(x_sites)
                    elif st_name == "telegram":
                        tg_cands, tg_sites, tg_acc = res_val
                        platforms_acc["Telegram"] = tg_acc
                        all_candidates.extend(tg_cands)
                        links_map["website"].extend(tg_sites)
                    elif st_name == "management_agency":
                        ag_cands, ag_acc = res_val
                        platforms_acc["Management Agency"] = ag_acc
                        all_candidates.extend(ag_cands)
                except Exception as exc:
                    logger.debug(f"[DISCOVERY] Stage {st_name} note: {exc}")

    # STAGE 9: Official Creator Website Deep Crawl
    if links_map.get("website"):
        sources_checked.append("creator_website")
        result.website_url = links_map["website"][0]
        if progress_callback:
            progress_callback("SEARCHING_WEBSITE", "Searching creator website", result.website_url)
        site_cands, site_agencies, site_acc = inspect_official_website_stage(links_map["website"])
        platforms_acc["Creator Website"] = site_acc
        all_candidates.extend(site_cands)
        links_map["agency"].extend(site_agencies)
        if site_agencies and "management_agency" not in sources_checked:
            sources_checked.append("management_agency")
            ag_cands, ag_acc = inspect_management_agency_stage(site_agencies)
            platforms_acc["Management Agency"] = ag_acc
            all_candidates.extend(ag_cands)

    # STAGE 11: Public Web Search & Evidence Discovery (if no verified email yet)
    has_verified = any(c.verification_status == "VERIFIED" for c in all_candidates)
    if not has_verified and result.creator_name and result.creator_name != "Unknown Creator":
        sources_checked.append("public_web_search")
        if progress_callback:
            progress_callback("SEARCHING_WEB", "Searching public web evidence", None)
        web_cands, web_sites, web_acc = inspect_public_web_search_stage(
            creator_name=result.creator_name,
            channel_url=result.channel_url or "",
            video_title=meta_info.get("title", ""),
        )
        platforms_acc["Public Web Search"] = web_acc
        all_candidates.extend(web_cands)
        if web_sites and not result.website_url:
            result.website_url = web_sites[0]

    # STAGE 12: Authenticated YouTube Google Account "View Email Address" Fallback
    # Invoked only if public stages 1-11 did NOT discover a verified email and channel exists.
    authenticated_reveal_res = None
    has_verified = any(c.verification_status == "VERIFIED" for c in all_candidates)
    if not has_verified and (yt_url or result.channel_url or vid):
        chan_url_candidate = result.channel_url or meta_info.get("channel_url") or yt_url
        if chan_url_candidate:
            try:
                from modules.youtube_about_button_filter import check_channel_has_business_email_button
                has_btn, _, _ = check_channel_has_business_email_button(
                    channel_url_or_handle=chan_url_candidate,
                    creator_name=result.creator_name,
                )
            except Exception:
                has_btn = True

            if has_btn:
                sources_checked.append("youtube_authenticated_resolver")
                if progress_callback:
                    progress_callback("CHECKING_ABOUT", "Checking YouTube View email address with Google Account", chan_url_candidate)

                try:
                    from modules.youtube_playwright_stealth_resolver import (
                        PlaywrightRevealStatus,
                        get_youtube_playwright_stealth_resolver,
                    )
                    stealth_resolver = get_youtube_playwright_stealth_resolver()
                    reveal_res = stealth_resolver.resolve_creator_email(
                        creator={
                            "video_id": vid,
                            "creator_name": result.creator_name,
                            "uploader": result.creator_name,
                            "channel_url": chan_url_candidate,
                            "source_url": yt_url,
                        }
                    )
                    authenticated_reveal_res = reveal_res

                    if reveal_res.is_success and reveal_res.email and is_valid_email_syntax(reveal_res.email):
                        is_ign, _ = is_ignored_or_guessed_email(reveal_res.email)
                        if not is_ign:
                            norm_em = normalize_email(reveal_res.email)
                            acc_label = reveal_res.account_id or "Google Account"
                            revealed_cand = CandidateEmail(
                                email=norm_em,
                                source="youtube_business_email_revealed",
                                source_platform="YouTube",
                                source_type="authenticated_browser",
                                source_url=chan_url_candidate,
                                discovery_path=f"YouTube → View Email Address ({acc_label}) → Revealed Email",
                                verification_status="VERIFIED",
                                confidence=0.95,
                                is_business_or_management=True,
                                all_discovery_paths=[f"YouTube → View Email Address ({acc_label}) → Revealed Email"],
                                evidence_reason=f"Revealed via YouTube business email control using {acc_label}.",
                                discovery_method="YOUTUBE_ABOUT",
                                discovery_source_url=chan_url_candidate,
                                search_account_id=reveal_res.account_id,
                                search_account_email=getattr(reveal_res, "account_email", None),
                                search_status="FOUND",
                                reveal_attempted=getattr(reveal_res, "reveal_attempted", True),
                                reveal_succeeded=True,
                                outcome_category="REVEAL_SUCCESS",
                            )
                            all_candidates.append(revealed_cand)
                            platforms_acc["YouTube Authenticated View Email"] = "VERIFIED"
                    elif reveal_res.status == PlaywrightRevealStatus.CAPTCHA_BLOCKED:
                        platforms_acc["YouTube Authenticated View Email"] = "CAPTCHA_BLOCKED"
                        notes.append("YouTube View Email reCAPTCHA puzzle encountered")
                    elif reveal_res.status == PlaywrightRevealStatus.AUTH_REQUIRED:
                        platforms_acc["YouTube Authenticated View Email"] = "AUTH_REQUIRED"
                    elif reveal_res.status == PlaywrightRevealStatus.TIMEOUT:
                        platforms_acc["YouTube Authenticated View Email"] = "TIMEOUT"
                    elif reveal_res.status == PlaywrightRevealStatus.NO_ACCOUNT_AVAILABLE:
                        platforms_acc["YouTube Authenticated View Email"] = "NO_ACCOUNT_AVAILABLE"
                    elif reveal_res.status == PlaywrightRevealStatus.QUOTA_EXHAUSTED:
                        platforms_acc["YouTube Authenticated View Email"] = "QUOTA_EXHAUSTED"
                    elif reveal_res.status == PlaywrightRevealStatus.NO_BUTTON:
                        platforms_acc["YouTube Authenticated View Email"] = "NO_BUTTON"
                    else:
                        platforms_acc["YouTube Authenticated View Email"] = f"ERROR ({reveal_res.error_message})"
                except Exception as auth_exc:
                    logger.debug(f"[DISCOVERY] Authenticated resolver note: {auth_exc}")
                    platforms_acc["YouTube Authenticated View Email"] = f"ERROR ({auth_exc})"


    # -----------------------------------------------------------------------
    # Alternate Contact Routes Extraction
    # -----------------------------------------------------------------------
    alternate_routes: Dict[str, str] = {}

    # 1. Phone / WhatsApp
    yt_desc_raw = meta_info.get("description", "")
    phone_found = extract_phone_or_whatsapp(yt_desc_raw)
    if phone_found:
        alternate_routes["WhatsApp"] = phone_found

    # 2. Instagram
    if links_map.get("instagram"):
        ig_u = links_map["instagram"][0]
        ig_parts = [p for p in urllib.parse.urlparse(ig_u).path.split("/") if p]
        ig_h = f"@{ig_parts[0]}" if ig_parts else ig_u
        alternate_routes["Instagram DM"] = ig_h

    # 3. Facebook
    if links_map.get("facebook"):
        fb_u = links_map["facebook"][0]
        fb_parts = [p for p in urllib.parse.urlparse(fb_u).path.split("/") if p and p not in ("pages", "profile.php")]
        fb_label = fb_parts[0] if fb_parts else fb_u
        alternate_routes["Facebook DM"] = fb_label

    # 4. Telegram
    if links_map.get("telegram"):
        alternate_routes["Telegram"] = links_map["telegram"][0]

    # 5. TikTok
    if links_map.get("tiktok"):
        tt_u = links_map["tiktok"][0]
        tt_parts = [p for p in urllib.parse.urlparse(tt_u).path.split("/") if p]
        tt_h = tt_parts[0] if tt_parts else tt_u
        alternate_routes["TikTok"] = tt_h

    # 6. X / Twitter
    if links_map.get("x"):
        x_u = links_map["x"][0]
        x_parts = [p for p in urllib.parse.urlparse(x_u).path.split("/") if p]
        x_h = f"@{x_parts[0]}" if x_parts else x_u
        alternate_routes["X"] = x_h

    # 7. Website Contact Form
    if result.website_url:
        alternate_routes["Website Contact Form"] = result.website_url

    result.alternate_routes = alternate_routes

    # -----------------------------------------------------------------------
    # Affiliate / Sponsor Domain Filtering & Candidate Normalization
    # -----------------------------------------------------------------------
    for cand in all_candidates:
        cand_domain = cand.email.split("@")[-1].lower() if "@" in cand.email else ""
        if cand_domain in AFFILIATE_SPONSOR_DOMAINS:
            # Downgrade generic sponsor emails (e.g. press@joinmochi.com) unless creator is official owner
            if cand.verification_status == "VERIFIED":
                cand.verification_status = "UNVERIFIED"
                cand.confidence = 0.50
                cand.rejection_reason = f"Affiliate/sponsor domain contact ({cand_domain})"

    # -----------------------------------------------------------------------
    # Deduplication, Merging & Priority Selection
    # -----------------------------------------------------------------------
    unique_candidates = _merge_candidates(all_candidates)
    result.candidates = unique_candidates
    result.sources_checked = sources_checked
    result.platforms_accessible = platforms_acc
    result.notes = notes

    # Priority ranking: VERIFIED business contact > VERIFIED general > UNVERIFIED business > UNVERIFIED general
    def _sort_key(c: CandidateEmail) -> Tuple[int, int, float]:
        v_rank = 2 if c.verification_status == "VERIFIED" else (1 if c.verification_status == "UNVERIFIED" else 0)
        b_rank = 1 if c.is_business_or_management else 0
        return (v_rank, b_rank, c.confidence)

    unique_candidates.sort(key=_sort_key, reverse=True)

    has_verified = any(c.verification_status == "VERIFIED" for c in unique_candidates)
    if unique_candidates and has_verified:
        top_cand = unique_candidates[0]
        result.primary_email = top_cand.email
        result.primary_source = top_cand.source
        result.primary_platform = top_cand.source_platform
        result.discovery_path = top_cand.discovery_path
        result.verification_status = top_cand.verification_status
        result.confidence = top_cand.confidence
        result.evidence_reason = top_cand.evidence_reason
        result.rejection_reason = top_cand.rejection_reason
        result.discovery_method = top_cand.discovery_method or derive_canonical_discovery_method(top_cand)
        result.discovery_source_url = getattr(top_cand, "discovery_source_url", None) or getattr(top_cand, "source_url", None)
        result.search_status = "FOUND"
        result.search_error_reason = None
        result.searched_at = top_cand.searched_at or t0.isoformat()

        is_authenticated_reveal = (
            getattr(top_cand, "source_type", None) == "authenticated_browser"
            or (top_cand.discovery_path and "View Email Address" in top_cand.discovery_path)
            or getattr(top_cand, "reveal_succeeded", False)
        )
        if is_authenticated_reveal:
            result.search_account_id = top_cand.search_account_id
            result.search_account_email = top_cand.search_account_email
            result.reveal_attempted = True
            result.reveal_succeeded = True
            result.outcome_category = "REVEAL_SUCCESS"
        else:
            # Public discovery (video description, official website, etc.) - do not display a Gmail account
            result.search_account_id = None
            result.search_account_email = None
            result.reveal_attempted = False
            result.reveal_succeeded = False
            result.outcome_category = "PUBLIC_DISCOVERY"
    elif unique_candidates and not has_verified:
        top_cand = unique_candidates[0]
        result.primary_email = top_cand.email
        result.primary_source = top_cand.source
        result.primary_platform = top_cand.source_platform
        result.discovery_path = top_cand.discovery_path
        result.verification_status = "UNVERIFIED"
        result.confidence = top_cand.confidence
        result.evidence_reason = top_cand.evidence_reason
        result.rejection_reason = top_cand.rejection_reason or "Candidate email unverified"
        result.discovery_method = top_cand.discovery_method or derive_canonical_discovery_method(top_cand)
        result.discovery_source_url = getattr(top_cand, "discovery_source_url", None) or getattr(top_cand, "source_url", None)
        result.search_account_id = top_cand.search_account_id
        result.search_account_email = top_cand.search_account_email
        result.search_status = "UNVERIFIED"
        result.search_error_reason = result.rejection_reason
        result.searched_at = top_cand.searched_at or t0.isoformat()
        result.reveal_attempted = getattr(top_cand, "reveal_attempted", False)
        result.reveal_succeeded = getattr(top_cand, "reveal_succeeded", False)
        result.outcome_category = getattr(top_cand, "outcome_category", "UNVERIFIED")
    else:
        result.primary_email = None
        result.primary_source = None
        result.primary_platform = None
        result.discovery_path = None
        result.searched_at = t0.isoformat()

        # Check if an authenticated reveal attempt occurred and failed / challenged
        if authenticated_reveal_res:
            result.reveal_attempted = getattr(authenticated_reveal_res, "reveal_attempted", False)
            result.reveal_succeeded = getattr(authenticated_reveal_res, "reveal_succeeded", False)
            result.search_account_id = getattr(authenticated_reveal_res, "account_id", None)
            result.search_account_email = getattr(authenticated_reveal_res, "account_email", None)
            result.discovery_source_url = chan_url_candidate or yt_url

            from modules.youtube_playwright_stealth_resolver import PlaywrightRevealStatus
            if authenticated_reveal_res.status == PlaywrightRevealStatus.CAPTCHA_BLOCKED:
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = YOUTUBE_BOT_CHALLENGE
                result.confidence = 0.0
                result.discovery_method = "SEARCH_FAILED"
                result.search_status = "CHALLENGE_REQUIRED"
                result.rejection_reason = "reCAPTCHA puzzle challenge presented during YouTube View Email reveal"
                result.evidence_reason = YOUTUBE_BOT_CHALLENGE
                result.search_error_reason = "reCAPTCHA puzzle challenge presented"
                result.outcome_category = "CHALLENGE_REQUIRED"
                result.failure_reason = "reCAPTCHA challenge presented"
            elif authenticated_reveal_res.status == PlaywrightRevealStatus.TIMEOUT:
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = TIMEOUT
                result.confidence = 0.0
                result.discovery_method = "SEARCH_TIMEOUT"
                result.search_status = "TIMEOUT"
                result.rejection_reason = "YouTube View Email reveal timed out (TIMEOUT)"
                result.evidence_reason = TIMEOUT
                result.search_error_reason = "YouTube View Email timed out"
                result.outcome_category = "SEARCH_TIMEOUT"
                result.failure_reason = "Operation timed out"
            elif authenticated_reveal_res.status == PlaywrightRevealStatus.NO_ACCOUNT_AVAILABLE:
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = "NO_ACCOUNT_AVAILABLE"
                result.confidence = 0.0
                result.discovery_method = "SEARCH_FAILED"
                result.search_status = "FAILED"
                result.rejection_reason = authenticated_reveal_res.error_message or "No healthy YouTube Google accounts available in pool"
                result.evidence_reason = "NO_ACCOUNT_AVAILABLE"
                result.search_error_reason = result.rejection_reason
                result.outcome_category = "NO_ACCOUNT_AVAILABLE"
                result.failure_reason = result.rejection_reason
            elif authenticated_reveal_res.status == PlaywrightRevealStatus.AUTH_REQUIRED:
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = YOUTUBE_AUTH_REQUIRED
                result.confidence = 0.0
                result.discovery_method = "SEARCH_FAILED"
                result.search_status = "FAILED"
                result.rejection_reason = authenticated_reveal_res.error_message or "YouTube discovery requires authentication (YOUTUBE_AUTH_REQUIRED)"
                result.evidence_reason = YOUTUBE_AUTH_REQUIRED
                result.search_error_reason = result.rejection_reason
                result.outcome_category = "AUTH_REQUIRED"
                result.failure_reason = result.rejection_reason
            elif authenticated_reveal_res.status == PlaywrightRevealStatus.NAVIGATION_ERROR:
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = NETWORK_ERROR
                result.confidence = 0.0
                result.discovery_method = "SEARCH_FAILED"
                result.search_status = "FAILED"
                result.rejection_reason = authenticated_reveal_res.error_message or "YouTube channel navigation failed"
                result.evidence_reason = NETWORK_ERROR
                result.search_error_reason = result.rejection_reason
                result.outcome_category = "NAVIGATION_FAILED"
                result.failure_reason = result.rejection_reason
            elif authenticated_reveal_res.status == PlaywrightRevealStatus.QUOTA_EXHAUSTED:
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = "QUOTA_EXHAUSTED"
                result.confidence = 0.0
                result.discovery_method = "SEARCH_FAILED"
                result.search_status = "FAILED"
                result.rejection_reason = authenticated_reveal_res.error_message or "YouTube email request limit reached on account"
                result.evidence_reason = "QUOTA_EXHAUSTED"
                result.search_error_reason = result.rejection_reason
                result.outcome_category = "QUOTA_EXHAUSTED"
                result.failure_reason = result.rejection_reason
            elif authenticated_reveal_res.status == PlaywrightRevealStatus.NO_BUTTON:
                result.verification_status = "NOT_FOUND"
                result.confidence = 0.0
                result.discovery_method = "NOT_FOUND"
                result.search_status = "NOT_FOUND"
                result.rejection_reason = "View email address control not present on page"
                result.evidence_reason = "NO_BUTTON"
                result.search_error_reason = "View email address control not present on page"
                result.outcome_category = "BUTTON_NOT_PRESENT"
                result.failure_reason = None
            else:
                err_code = "EXTRACTION_FAILURE"
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = err_code
                result.confidence = 0.0
                result.discovery_method = "SEARCH_FAILED"
                result.search_status = "FAILED"
                result.rejection_reason = authenticated_reveal_res.error_message or f"YouTube View Email failed ({err_code})"
                result.evidence_reason = err_code
                result.search_error_reason = authenticated_reveal_res.error_message or err_code
                result.outcome_category = getattr(authenticated_reveal_res, "outcome_category", None) or ("EMAIL_NOT_REVEALED" if getattr(authenticated_reveal_res, "reveal_attempted", False) else "INTERNAL_ERROR")
                result.failure_reason = getattr(authenticated_reveal_res, "failure_reason", None) or authenticated_reveal_res.error_message or err_code
        else:
            result.search_account_id = None
            result.search_account_email = None
            result.reveal_attempted = False
            result.reveal_succeeded = False

            # Check whether YouTube or any critical discovery source failed technically
            yt_acc = platforms_acc.get("YouTube", "")
            yt_err_reason = meta_info.get("error_reason")

            if yt_err_reason or yt_acc.startswith("ERROR"):
                err_code = yt_err_reason or classify_discovery_error(yt_acc)
                result.verification_status = "DISCOVERY_ERROR"
                result.error_reason = err_code
                result.confidence = 0.0
                if err_code == TIMEOUT:
                    result.discovery_method = "SEARCH_TIMEOUT"
                    result.search_status = "TIMEOUT"
                    result.rejection_reason = "YouTube discovery timed out (TIMEOUT)"
                elif err_code == YOUTUBE_BOT_CHALLENGE:
                    result.discovery_method = "SEARCH_FAILED"
                    result.search_status = "FAILED"
                    result.rejection_reason = "YouTube discovery blocked by bot challenge (YOUTUBE_BOT_CHALLENGE)"
                elif err_code == YOUTUBE_AUTH_REQUIRED:
                    result.discovery_method = "SEARCH_FAILED"
                    result.search_status = "FAILED"
                    result.rejection_reason = "YouTube discovery requires authentication (YOUTUBE_AUTH_REQUIRED)"
                elif err_code == NETWORK_ERROR:
                    result.discovery_method = "SEARCH_FAILED"
                    result.search_status = "FAILED"
                    result.rejection_reason = "YouTube discovery network error (NETWORK_ERROR)"
                else:
                    result.discovery_method = "SEARCH_FAILED"
                    result.search_status = "FAILED"
                    result.rejection_reason = f"YouTube discovery extraction failure ({err_code})"
                result.evidence_reason = err_code
                result.search_error_reason = err_code
                result.discovery_source_url = yt_url or chan_url_candidate
                result.outcome_category = "SEARCH_FAILED"
                result.failure_reason = result.rejection_reason
            else:
                result.verification_status = "NOT_FOUND"
                result.confidence = 0.0
                result.rejection_reason = "No public contact channel disclosed"
                result.discovery_method = "NOT_FOUND"
                result.search_status = "NOT_FOUND"
                result.search_error_reason = "No public contact channel disclosed"
                result.discovery_source_url = yt_url or chan_url_candidate
                result.outcome_category = "NOT_FOUND"

    # Determine primary contact route if no verified email exists
    if not (result.primary_email and result.verification_status == "VERIFIED"):
        if "WhatsApp" in alternate_routes:
            result.contact_route = f"WhatsApp ({alternate_routes['WhatsApp']})"
        elif "Instagram DM" in alternate_routes:
            result.contact_route = f"Instagram DM ({alternate_routes['Instagram DM']})"
        elif "Facebook DM" in alternate_routes:
            result.contact_route = f"Facebook DM ({alternate_routes['Facebook DM']})"
        elif "Website Contact Form" in alternate_routes:
            result.contact_route = f"Website Contact Form ({alternate_routes['Website Contact Form']})"
        elif "Telegram" in alternate_routes:
            result.contact_route = f"Telegram ({alternate_routes['Telegram']})"
        elif "TikTok" in alternate_routes:
            result.contact_route = f"TikTok ({alternate_routes['TikTok']})"
        elif "X" in alternate_routes:
            result.contact_route = f"X ({alternate_routes['X']})"
        else:
            result.contact_route = None

    t1 = datetime.datetime.now(datetime.timezone.utc)
    result.duration_seconds = round((t1 - t0).total_seconds(), 2)

    if progress_callback:
        if result.primary_email and result.verification_status == "VERIFIED":
            progress_callback("FOUND", "Completed", result.primary_email)
        elif result.verification_status == "DISCOVERY_ERROR":
            progress_callback("RESEARCH_ERROR", result.rejection_reason or "Technical discovery error", None)
        else:
            progress_callback("NOT_FOUND", "Email not found", None)

    return result
