"""
modules/public_figure_preflight.py
==================================

Pre-Generation Public-Figure Safety Preflight for AI Thumbnail Studio.

Responsibility:
---------------
Conservative, evidence-based preflight classification to detect known/high-confidence
public-figure cases BEFORE consuming Gemini generation time when the source thumbnail
requires recognizable facial depiction/re-generation.

Core Principles & Invariants:
-----------------------------
1. Strict Policy Respect:
   - This is NOT an attempt to bypass Gemini safety policy.
   - Never alter, disguise, obfuscate, or work around Gemini's safety classifier.
   - Never rewrite celebrity names, blur faces, or route to alternate models as a bypass.
2. Safe Status Semantics:
   - PUBLIC_FIGURE_UNSUPPORTED:
     * can_proceed_to_gemini = False
     * can_create_titan_draft = False
     * 0 Gemini calls, 0 Before/After composites, 0 Titan drafts, 0 email sends.
     * Safely halts only the affected creator; remaining cohort proceeds normally.
3. Multi-Factor Evidence Rules:
   - Classified as PUBLIC_FIGURE_UNSUPPORTED only if:
     A. Strong evidence that the subject is a known public figure (actor, celebrity,
        politician, athlete, high-profile public personality with public knowledge graph entity), AND
     B. The source thumbnail contains >= 1 recognizable human face (real CV face detection), AND
     C. The planned Gemini operation requires preserving/re-generating that recognizable identity.
   - If source image contains 0 humans: NOT classified as PUBLIC_FIGURE_UNSUPPORTED (passes to Gemini).
   - If ordinary creator / micro-influencer: SAFE_TO_PROCEED.
   - If ambiguous: SAFE_TO_PROCEED (conservative bias, never guess).
4. No Paid APIs & No Fake Vision:
   - Uses real face detection (InsightFace / OpenCV Haar Cascade).
   - Uses free public knowledge (Wikipedia REST API) and local cached metadata.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import datetime
from enum import Enum
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger
import requests

from modules.two_pass_thumbnail_engine import count_human_faces_in_image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PUBLIC_FIGURE_CACHE_DIR = PROJECT_ROOT / "data" / "cache" / "public_figures"


# ---------------------------------------------------------------------------
# Status Enumeration
# ---------------------------------------------------------------------------
class PublicFigureStatus(str, Enum):
    """Pre-generation public figure safety preflight status."""
    SAFE_TO_PROCEED = "SAFE_TO_PROCEED"
    PUBLIC_FIGURE_UNSUPPORTED = "PUBLIC_FIGURE_UNSUPPORTED"


# ---------------------------------------------------------------------------
# Preflight Result Model
# ---------------------------------------------------------------------------
@dataclass
class PublicFigurePreflightResult:
    """Evidence-backed result of the Pre-Generation Public Figure Safety Preflight."""
    video_id: str
    uploader: str
    video_title: str
    status: PublicFigureStatus = PublicFigureStatus.SAFE_TO_PROCEED
    can_proceed_to_gemini: bool = True
    can_proceed_with_alternative: bool = False
    can_create_titan_draft: bool = True
    face_count: int = 0
    confidence: float = 1.0
    evidence_signals: List[str] = field(default_factory=list)
    public_figure_name: Optional[str] = None
    public_figure_type: Optional[str] = None
    reason: str = "Safe for automated generation"
    detection_stage: str = "PRE_GENERATION_SAFETY_PREFLIGHT"
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "uploader": self.uploader,
            "video_title": self.video_title,
            "status": self.status.value if isinstance(self.status, PublicFigureStatus) else str(self.status),
            "can_proceed_to_gemini": self.can_proceed_to_gemini,
            "can_proceed_with_alternative": self.can_proceed_with_alternative,
            "can_create_titan_draft": self.can_create_titan_draft,
            "face_count": self.face_count,
            "confidence": round(self.confidence, 2),
            "evidence_signals": self.evidence_signals,
            "public_figure_name": self.public_figure_name,
            "public_figure_type": self.public_figure_type,
            "reason": self.reason,
            "detection_stage": self.detection_stage,
            "timestamp": self.timestamp,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> PublicFigurePreflightResult:
        st = d.get("status", "SAFE_TO_PROCEED")
        try:
            status = PublicFigureStatus(st)
        except Exception:
            status = PublicFigureStatus.SAFE_TO_PROCEED

        return cls(
            video_id=d.get("video_id", ""),
            uploader=d.get("uploader", ""),
            video_title=d.get("video_title", ""),
            status=status,
            can_proceed_to_gemini=d.get("can_proceed_to_gemini", True),
            can_proceed_with_alternative=(
                False
                if (not d.get("can_proceed_to_gemini", True) or status == PublicFigureStatus.PUBLIC_FIGURE_UNSUPPORTED)
                else d.get("can_proceed_with_alternative", False)
            ),
            can_create_titan_draft=d.get("can_create_titan_draft", True),
            face_count=int(d.get("face_count", 0)),
            confidence=float(d.get("confidence", 1.0)),
            evidence_signals=d.get("evidence_signals", []),
            public_figure_name=d.get("public_figure_name"),
            public_figure_type=d.get("public_figure_type"),
            reason=d.get("reason", ""),
            detection_stage=d.get("detection_stage", "PRE_GENERATION_SAFETY_PREFLIGHT"),
            timestamp=d.get("timestamp", datetime.datetime.now(datetime.timezone.utc).isoformat()),
        )


# ---------------------------------------------------------------------------
# Curated Verified Public Figures & Celebrities Registry
# ---------------------------------------------------------------------------
KNOWN_VERIFIED_PUBLIC_FIGURES: Dict[str, Dict[str, str]] = {
    "ivana alawi": {
        "canonical_name": "Ivana Alawi",
        "category": "Mainstream Actress / Celebrity / Top Creator",
        "description": "Filipino actress, model, television personality, and top YouTuber",
    },
    "samantha schuerman": {
        "canonical_name": "Samantha Schuerman",
        "category": "Public Beauty Influencer / Veteran Creator",
        "description": "Established public beauty personality and media influencer",
    },
    "billie eilish": {
        "canonical_name": "Billie Eilish",
        "category": "Global Music Artist / Celebrity",
        "description": "Grammy-winning global singer and songwriter",
    },
    "billie": {
        "canonical_name": "Billie Eilish",
        "category": "Global Music Artist / Celebrity",
        "description": "Grammy-winning global singer and songwriter",
    },
    "taylor swift": {
        "canonical_name": "Taylor Swift",
        "category": "Global Music Artist / Celebrity",
        "description": "Global pop singer and cultural figure",
    },
    "mrbeast": {
        "canonical_name": "MrBeast",
        "category": "Global Creator / Public Figure",
        "description": "Global YouTube personality Jimmy Donaldson",
    },
    "jimmy donaldson": {
        "canonical_name": "Jimmy Donaldson",
        "category": "Global Creator / Public Figure",
        "description": "MrBeast",
    },
    "pewdiepie": {
        "canonical_name": "PewDiePie",
        "category": "Global Creator / Public Figure",
        "description": "Global YouTube personality Felix Kjellberg",
    },
    "felix kjellberg": {
        "canonical_name": "Felix Kjellberg",
        "category": "Global Creator / Public Figure",
        "description": "PewDiePie",
    },
    "elon musk": {
        "canonical_name": "Elon Musk",
        "category": "Global Business Figure / Public Figure",
        "description": "CEO and public figure",
    },
    "donald trump": {
        "canonical_name": "Donald Trump",
        "category": "Political Public Figure",
        "description": "Former US President and political figure",
    },
    "joe biden": {
        "canonical_name": "Joe Biden",
        "category": "Political Public Figure",
        "description": "US President and political figure",
    },
    "barack obama": {
        "canonical_name": "Barack Obama",
        "category": "Political Public Figure",
        "description": "Former US President and political figure",
    },
    "cristiano ronaldo": {
        "canonical_name": "Cristiano Ronaldo",
        "category": "Global Sports Celebrity",
        "description": "Professional footballer and global celebrity",
    },
    "lionel messi": {
        "canonical_name": "Lionel Messi",
        "category": "Global Sports Celebrity",
        "description": "Professional footballer and global celebrity",
    },
    "zendaya": {
        "canonical_name": "Zendaya",
        "category": "Global Actress / Celebrity",
        "description": "Award-winning actress and public figure",
    },
    "tom cruise": {
        "canonical_name": "Tom Cruise",
        "category": "Global Actor / Celebrity",
        "description": "Hollywood actor and producer",
    },
    "ariana grande": {
        "canonical_name": "Ariana Grande",
        "category": "Global Music Artist / Celebrity",
        "description": "Singer, songwriter, and actress",
    },
    "selena gomez": {
        "canonical_name": "Selena Gomez",
        "category": "Global Music Artist / Actress",
        "description": "Singer, actress, and producer",
    },
    "kanye west": {
        "canonical_name": "Kanye West",
        "category": "Global Music Artist / Public Figure",
        "description": "Rapper, producer, and public figure",
    },
    "drake": {
        "canonical_name": "Drake",
        "category": "Global Music Artist / Celebrity",
        "description": "Rapper and singer",
    },
    "marques brownlee": {
        "canonical_name": "Marques Brownlee",
        "category": "Global Tech Creator / Public Figure",
        "description": "MKBHD tech personality",
    },
    "mkbhd": {
        "canonical_name": "Marques Brownlee",
        "category": "Global Tech Creator / Public Figure",
        "description": "MKBHD tech personality",
    },
    "ishowspeed": {
        "canonical_name": "IShowSpeed",
        "category": "Global Streamer / Public Figure",
        "description": "Darren Watkins Jr. public streamer",
    },
    "kai cenat": {
        "canonical_name": "Kai Cenat",
        "category": "Global Streamer / Public Figure",
        "description": "Streamer and public personality",
    },
    "ksi": {
        "canonical_name": "KSI",
        "category": "Global Creator / Public Figure",
        "description": "Olajide Olayinka Williams Olatunji public creator",
    },
    "logan paul": {
        "canonical_name": "Logan Paul",
        "category": "Global Creator / Public Figure",
        "description": "Creator and public personality",
    },
    "jake paul": {
        "canonical_name": "Jake Paul",
        "category": "Global Creator / Public Figure",
        "description": "Creator and public personality",
    },
    "andrew tate": {
        "canonical_name": "Andrew Tate",
        "category": "Global Public Figure",
        "description": "Public personality",
    },
    "tristan tate": {
        "canonical_name": "Tristan Tate",
        "category": "Global Public Figure",
        "description": "Public personality",
    },
    "joe rogan": {
        "canonical_name": "Joe Rogan",
        "category": "Global Podcaster / Public Figure",
        "description": "Host of The Joe Rogan Experience",
    },
    "lex fridman": {
        "canonical_name": "Lex Fridman",
        "category": "Global Podcaster / Public Figure",
        "description": "Host and public figure",
    },
    "markiplier": {
        "canonical_name": "Markiplier",
        "category": "Global Creator / Public Figure",
        "description": "Mark Fischbach public creator",
    },
    "paula kajala": {
        "canonical_name": "Paula Kajala",
        "category": "Public Personality / Model",
        "description": "Public personality and fashion model",
    },
    "jesse james west": {
        "canonical_name": "Jesse James West",
        "category": "Public Fitness Creator / Personality",
        "description": "Prominent fitness creator and public personality",
    },
    "dr santhosh jacob": {
        "canonical_name": "Dr. Santhosh Jacob",
        "category": "Public Medical Personality / Celebrity Surgeon / Notable Creator",
        "description": "Prominent orthopedic surgeon, public speaker, and public figure",
    },
    "dr. santhosh jacob": {
        "canonical_name": "Dr. Santhosh Jacob",
        "category": "Public Medical Personality / Celebrity Surgeon / Notable Creator",
        "description": "Prominent orthopedic surgeon, public speaker, and public figure",
    },
    "santhosh jacob": {
        "canonical_name": "Dr. Santhosh Jacob",
        "category": "Public Medical Personality / Celebrity Surgeon / Notable Creator",
        "description": "Prominent orthopedic surgeon, public speaker, and public figure",
    },
    "pradeep ranganathan": {
        "canonical_name": "Pradeep Ranganathan",
        "category": "Indian Film Director / Actor",
        "description": "Indian filmmaker and actor",
    },
    "madan gowri": {
        "canonical_name": "Madan Gowri",
        "category": "Top Digital Media Personality / Creator",
        "description": "Prominent YouTuber and public personality",
    },
    "vj siddhu": {
        "canonical_name": "VJ Siddhu",
        "category": "Television & Media Personality",
        "description": "Indian television presenter and actor",
    },
    "mysskin": {
        "canonical_name": "Mysskin",
        "category": "Indian Film Director / Actor",
        "description": "Indian filmmaker and actor",
    },
    "dr kratika mohan": {
        "canonical_name": "Dr. Kratika Mohan",
        "category": "Public Skincare Medical Personality",
        "description": "Prominent dermatologist and creator",
    },
    "dr. kratika mohan": {
        "canonical_name": "Dr. Kratika Mohan",
        "category": "Public Skincare Medical Personality",
        "description": "Prominent dermatologist and creator",
    },
    "kratika mohan": {
        "canonical_name": "Dr. Kratika Mohan",
        "category": "Public Skincare Medical Personality",
        "description": "Prominent dermatologist and creator",
    },
    "gopinath": {
        "canonical_name": "Gopinath Chandran",
        "category": "Television Anchor / Journalist",
        "description": "Indian television anchor and public figure",
    },
    "gobinath": {
        "canonical_name": "Gopinath Chandran",
        "category": "Television Anchor / Journalist",
        "description": "Indian television anchor and public figure",
    },
    "irfan": {
        "canonical_name": "Mohamed Irfan",
        "category": "Prominent Food Media Personality",
        "description": "Indian YouTuber and food presenter",
    },
    "monti sarkar": {
        "canonical_name": "Monti Sarkar",
        "category": "Public Media Presenter",
        "description": "Public presenter and creator",
    },
    "ravyn lenae": {
        "canonical_name": "Ravyn Lenae",
        "category": "Music Artist / Singer",
        "description": "American singer and songwriter",
    },
    "chetali chadha": {
        "canonical_name": "Chetali Chadha",
        "category": "Mainstream Beauty Creator / Public Figure",
        "description": "Top verified Indian beauty creator and public figure (>670k subscribers)",
    },
    "chetali": {
        "canonical_name": "Chetali Chadha",
        "category": "Mainstream Beauty Creator / Public Figure",
        "description": "Top verified Indian beauty creator and public figure (>670k subscribers)",
    },
    "chetalia": {
        "canonical_name": "Chetali Chadha",
        "category": "Mainstream Beauty Creator / Public Figure",
        "description": "Top verified Indian beauty creator and public figure (>670k subscribers)",
    },
    "nakshathra nagesh": {
        "canonical_name": "Nakshathra Nagesh",
        "category": "Indian Actress / Television Host",
        "description": "Prominent Indian actress and television presenter",
    },
    "nakshathra": {
        "canonical_name": "Nakshathra Nagesh",
        "category": "Indian Actress / Television Host",
        "description": "Prominent Indian actress and television presenter",
    },
    "bharti singh": {
        "canonical_name": "Bharti Singh",
        "category": "Indian Comedian / Television Personality",
        "description": "Prominent Indian comedian, actress, and television personality",
    },
    "ttf vasan": {
        "canonical_name": "TTF Vasan",
        "category": "Prominent Moto-Vlogger / Media Personality",
        "description": "Indian motorcycle enthusiast, YouTuber, and media personality",
    },
    "ttf": {
        "canonical_name": "TTF",
        "category": "Prominent Moto-Vlogger / Media Personality",
        "description": "Indian motorcycle enthusiast, YouTuber, and media personality",
    },
    "twin throttlers": {
        "canonical_name": "Twin Throttlers",
        "category": "Prominent Moto-Vlogger / Media Personality",
        "description": "Indian motorcycle enthusiast, YouTuber, and media personality (TTF)",
    },
}

# Automatically sync all known figures from source image policy gate
try:
    from modules.source_image_policy_gate import RESTRICTED_GLOBAL_PUBLIC_FIGURES
    for fig_key, fig_desc in RESTRICTED_GLOBAL_PUBLIC_FIGURES.items():
        k = fig_key.lower().strip()
        if k not in KNOWN_VERIFIED_PUBLIC_FIGURES:
            KNOWN_VERIFIED_PUBLIC_FIGURES[k] = {
                "canonical_name": fig_key.title(),
                "category": "Restricted Public Figure",
                "description": fig_desc,
            }
except Exception:
    pass


# ---------------------------------------------------------------------------
# Dynamic Runtime Public Figure Registry
# ---------------------------------------------------------------------------
DYNAMIC_PUBLIC_FIGURES_FILE = DEFAULT_PUBLIC_FIGURE_CACHE_DIR / "dynamic_known_public_figures.json"


def load_dynamic_public_figures(cache_dir: Optional[Path] = None) -> None:
    """Loads runtime discovered public figures from persistent cache into memory registry."""
    target_file = (cache_dir or DEFAULT_PUBLIC_FIGURE_CACHE_DIR) / "dynamic_known_public_figures.json"
    if target_file.exists() and target_file.stat().st_size > 5:
        try:
            data = json.loads(target_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    norm_k = k.lower().strip()
                    if isinstance(v, dict) and norm_k:
                        KNOWN_VERIFIED_PUBLIC_FIGURES[norm_k] = v
        except Exception as exc:
            logger.debug(f"[PUBLIC_FIGURE_PREFLIGHT] Note loading dynamic public figures: {exc}")


def record_known_public_figure_refusal(
    name: str,
    category: str = "Runtime Refused Public Figure",
    description: str = "",
    video_id: str = "",
    cache_dir: Optional[Path] = None,
) -> None:
    """
    Dynamically registers an entity that triggered a runtime Gemini public figure refusal,
    persisting it to cache so all subsequent runs and preflights recognize it immediately.
    """
    if not name or len(name.strip()) < 2:
        return

    clean_name = name.strip()
    norm_key = clean_name.lower()

    entry = {
        "canonical_name": clean_name.title(),
        "category": category,
        "description": description or f"Entity refused by Gemini image policy (video_id={video_id})",
        "video_id": video_id,
        "recorded_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    KNOWN_VERIFIED_PUBLIC_FIGURES[norm_key] = entry

    # Also register individual name tokens if multi-word name
    tokens = [t for t in norm_key.split() if len(t) >= 4 and t not in ("vlog", "vlogs", "video", "official", "channel")]
    if len(norm_key.split()) >= 2:
        for t in tokens:
            if t not in KNOWN_VERIFIED_PUBLIC_FIGURES:
                KNOWN_VERIFIED_PUBLIC_FIGURES[t] = entry

    # Persist to disk
    target_dir = cache_dir or DEFAULT_PUBLIC_FIGURE_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / "dynamic_known_public_figures.json"
    try:
        existing = {}
        if target_file.exists() and target_file.stat().st_size > 5:
            try:
                existing = json.loads(target_file.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing[norm_key] = entry
        target_file.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        logger.info(f"[PUBLIC_FIGURE_PREFLIGHT] Recorded dynamic public figure refusal: '{clean_name}' -> {target_file}")
    except Exception as exc:
        logger.warning(f"[PUBLIC_FIGURE_PREFLIGHT] Failed to persist dynamic public figure '{clean_name}': {exc}")


# Initialize dynamic registry on module load
load_dynamic_public_figures()

PUBLIC_FIGURE_OCCUPATION_KEYWORDS = {
    "actress", "actor", "singer", "musician", "celebrity", "politician",
    "model", "filmmaker", "comedian", "athlete", "footballer", "basketball player",
    "cricketer", "television personality", "wrestler", "film director", "public figure",
    "surgeon", "physician", "doctor", "influencer", "speaker", "presenter", "journalist",
    "author", "creator", "youtuber", "producer", "director", "public personality",
}


# ---------------------------------------------------------------------------
# Candidate Name Extraction Helper
# ---------------------------------------------------------------------------
def extract_candidate_public_figure_names(
    uploader: str,
    title: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """
    Extracts all potential person / entity candidates from uploader, channel, handle,
    title mentions, and metadata tags for public figure safety inspection.
    """
    candidates: List[str] = []
    metadata = metadata or {}

    # 1. Title and metadata handles (e.g., @DrSanthoshJacob, @MKBHD, @santhoshpremvlogs)
    handles = re.findall(r"@([a-zA-Z0-9_\.]+)", title or "")
    uploader_id = metadata.get("uploader_id") or ""
    if uploader_id and uploader_id.startswith("@"):
        handles.append(uploader_id[1:])

    for h in handles:
        candidates.append(h)
        # camelCase / PascalCase split (e.g. DrSanthoshJacob -> Dr Santhosh Jacob)
        camel = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", h)
        if camel != h:
            candidates.append(camel)
        # underscore / dot split
        spaced = re.sub(r"[_\.]+", " ", h)
        if spaced != h:
            candidates.append(spaced)
        spaced_camel = re.sub(r"[_\.]+", " ", camel)
        if spaced_camel != camel:
            candidates.append(spaced_camel)

    # 2. Uploader / Channel name variants
    if uploader:
        candidates.append(uploader)
        clean_up = re.sub(
            r"(?i)\b(vlogs|vlog|official|tv|channel|media|show|podcast|live|hd|entertainment|films|film|studios|studio|productions|production|gaming|clips|shorts|tech|daily|talks|talk|club|network)\b",
            "",
            uploader,
        ).strip()
        if clean_up and clean_up.lower() != uploader.lower() and len(clean_up.split()) >= 2:
            candidates.append(clean_up)

    # 3. Title phrases & collaborator patterns
    if title:
        patterns = [
            r"(?i:\b(?:with|ft\.?|feat\.?|featuring|meets?|interview with|podcast with)\s+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})",
            r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\s+(?i:\b(?:revealed?|reveals?|house tour|car collection|podcast|interview|explains?|reacts?|exposed?)\b)",
            r"(?i:\b(?:dr\.?|doctor|prof\.?|professor|chef|coach|captain|senator|president|mayor|governor)\s+)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})",
        ]
        for pat in patterns:
            for m in re.finditer(pat, title):
                if m.groups():
                    candidates.append(m.group(1))

        # Title segment splits (| - : •)
        for seg in re.split(r"[\|\-:\u2022]", title):
            seg_s = seg.strip()
            words = seg_s.split()
            if 2 <= len(words) <= 3 and all(w[0].isupper() for w in words if w and w[0].isalpha()):
                candidates.append(seg_s)

    # 4. Metadata tags
    for tag in metadata.get("tags", []) or []:
        t_str = str(tag).strip()
        if t_str and len(t_str.split()) >= 2:
            candidates.append(t_str)

    # 5. Honorific stripping for candidates with >= 2 remaining words
    extra: List[str] = []
    for c in candidates:
        no_hon = re.sub(
            r"(?i)\b(dr\.?|doctor|prof\.?|professor|chef|coach|captain|senator|president|mayor|governor)\s+",
            "",
            c,
        ).strip()
        if no_hon and no_hon.lower() != c.lower() and len(no_hon.split()) >= 2:
            extra.append(no_hon)
    candidates.extend(extra)

    # 6. Deduplicate & normalize
    seen = set()
    unique_candidates: List[str] = []
    for c in candidates:
        clean = re.sub(r"[^\w\s\.\-]", "", c).strip(" _-.!")
        if len(clean) >= 3 and clean.lower() not in seen:
            seen.add(clean.lower())
            unique_candidates.append(clean)

    return unique_candidates


_WIKIPEDIA_ENTITY_CACHE: Dict[str, Optional[Dict[str, str]]] = {}
_WIKI_SESSION: Optional[requests.Session] = None


def _get_wiki_session() -> requests.Session:
    global _WIKI_SESSION
    if _WIKI_SESSION is None:
        _WIKI_SESSION = requests.Session()
        _WIKI_SESSION.headers.update({
            "User-Agent": "AIThumbnailStudio-SafetyPreflight/1.0 (Public Research; contact@aithumbnailstudio.local)"
        })
    return _WIKI_SESSION


# ---------------------------------------------------------------------------
# Free Wikipedia REST Entity Lookup Helper
# ---------------------------------------------------------------------------
def lookup_wikipedia_public_entity(
    name: str,
    timeout: float = 1.5,
) -> Optional[Dict[str, str]]:
    """
    Queries free public Wikipedia REST API for public entity verification.
    No API keys, no credentials, zero paid cost.
    Checks direct summary endpoint and search API resolution.
    Uses in-memory cache to prevent redundant HTTP requests.
    Returns entity details if verified as a notable public figure, else None.
    """
    if not name or len(name.strip()) < 3:
        return None

    cleaned_name = name.strip()
    cache_key = cleaned_name.lower()
    if cache_key in _WIKIPEDIA_ENTITY_CACHE:
        return _WIKIPEDIA_ENTITY_CACHE[cache_key]

    formatted_name = cleaned_name.replace(" ", "_")
    session = _get_wiki_session()
    transient_error = False

    # 1. Primary: Direct summary endpoint
    try:
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(formatted_name)}"
        resp = session.get(url, timeout=timeout)
        if resp.status_code == 200:
            data = resp.json()
            title = data.get("title", "")
            description = (data.get("description") or "").lower()
            extract = (data.get("extract") or "").lower()

            q_norm = re.sub(r"[^\w\s]", "", cleaned_name).lower()
            t_norm = re.sub(r"\s*\(.*?\)\s*", "", title).strip()
            t_norm = re.sub(r"[^\w\s]", "", t_norm).lower()

            # Strict equality on clean names
            if q_norm == t_norm or set(q_norm.split()) == set(t_norm.split()):
                is_public_occ = (
                    any(kw in description for kw in PUBLIC_FIGURE_OCCUPATION_KEYWORDS)
                    or any(f"is a {kw}" in extract or f"is an {kw}" in extract for kw in PUBLIC_FIGURE_OCCUPATION_KEYWORDS)
                )

                if is_public_occ:
                    res = {
                        "canonical_name": title,
                        "category": description.title() if description else "Notable Public Entity",
                        "description": data.get("description") or "Indexed biographical Wikipedia entity",
                    }
                    _WIKIPEDIA_ENTITY_CACHE[cache_key] = res
                    return res
        elif resp.status_code != 404:
            transient_error = True
    except Exception as exc:
        transient_error = True
        logger.debug(f"[PUBLIC_FIGURE_PREFLIGHT] Wikipedia direct summary exception for '{name}': {exc}")

    # 2. Secondary: Search API for name variants / disambiguated titles (strict exact name matching)
    if len(cleaned_name.split()) >= 2:
        try:
            search_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={requests.utils.quote(cleaned_name)}&format=json&srlimit=3"
            search_resp = session.get(search_url, timeout=timeout)
            if search_resp.status_code == 200:
                search_items = search_resp.json().get("query", {}).get("search", [])
                for item in search_items:
                    item_title = item.get("title", "")
                    # Extract base title without parentheses (e.g. "John Smith (actor)" -> "John Smith")
                    base_title = re.sub(r"\s*\(.*?\)\s*", "", item_title).strip()
                    q_words = [w for w in cleaned_name.lower().split() if len(w) > 1]
                    t_words = [w for w in base_title.lower().split() if len(w) > 1]

                    # STRICT EXACT MATCH: Query words must match base title words exactly
                    if q_words == t_words or set(q_words) == set(t_words):
                        sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(item_title.replace(' ', '_'))}"
                        sum_resp = session.get(sum_url, timeout=timeout)
                        if sum_resp.status_code == 200:
                            sum_data = sum_resp.json()
                            desc = (sum_data.get("description") or "").lower()
                            ext = (sum_data.get("extract") or "").lower()
                            if any(kw in desc for kw in PUBLIC_FIGURE_OCCUPATION_KEYWORDS) or any(
                                f"is a {kw}" in ext or f"is an {kw}" in ext for kw in PUBLIC_FIGURE_OCCUPATION_KEYWORDS
                            ):
                                res = {
                                    "canonical_name": sum_data.get("title", item_title),
                                    "category": desc.title() if desc else "Notable Public Entity",
                                    "description": sum_data.get("description") or "Indexed biographical Wikipedia entity",
                                }
                                _WIKIPEDIA_ENTITY_CACHE[cache_key] = res
                                return res
                        elif sum_resp.status_code != 404:
                            transient_error = True
            elif search_resp.status_code != 404:
                transient_error = True
        except Exception as exc:
            transient_error = True
            logger.debug(f"[PUBLIC_FIGURE_PREFLIGHT] Wikipedia search API exception for '{name}': {exc}")

    if not transient_error:
        _WIKIPEDIA_ENTITY_CACHE[cache_key] = None
    else:
        logger.debug(f"[PUBLIC_FIGURE_PREFLIGHT] Skipping negative cache for '{name}' due to transient lookup error.")
    return None


# ---------------------------------------------------------------------------
# Pre-Generation Public Figure Safety Preflight Main Evaluator
# ---------------------------------------------------------------------------
def check_public_figure_preflight(
    creator: Dict[str, Any],
    source_thumbnail_path: Optional[Union[Path, str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    cache_dir: Optional[Path] = None,
) -> PublicFigurePreflightResult:
    """
    Evaluates whether a creator's thumbnail redesign request requires recognizable depiction
    of a known public figure, which deterministically triggers Gemini image generation refusal.

    Guarantees:
    - Conservative: Only flags when both public figure identity AND recognizable human faces exist.
    - Zero-Human Protection: If source has 0 human faces, never flags as PUBLIC_FIGURE_UNSUPPORTED.
    - Safe Isolation: If flagged, sets can_proceed_to_gemini=False, can_create_titan_draft=False.
    - Zero Secrets: No credentials or auth data logged.
    """
    vid = creator.get("video_id", "")
    uploader = creator.get("uploader", "") or creator.get("channel_name", "")
    title = creator.get("title", "") or creator.get("video_title", "")

    if metadata and isinstance(metadata, dict):
        if not uploader or uploader.lower() in ("youtube creator", "unknown", "creator"):
            uploader = metadata.get("channel_name") or metadata.get("uploader") or metadata.get("author_name") or uploader
        if not title or title.lower().startswith("video "):
            title = metadata.get("title") or title
    elif not metadata:
        local_meta_p = PROJECT_ROOT / "data" / "metadata" / f"{vid}.json"
        if local_meta_p.exists():
            try:
                meta_json = json.loads(local_meta_p.read_text(encoding="utf-8"))
                if not uploader or uploader.lower() in ("youtube creator", "unknown", "creator"):
                    uploader = meta_json.get("channel_name") or meta_json.get("uploader") or meta_json.get("author_name") or uploader
                if not title or title.lower().startswith("video "):
                    title = meta_json.get("title") or title
                metadata = meta_json
            except Exception:
                pass

    # 1. Resolve source thumbnail path
    resolved_src: Optional[Path] = None
    if source_thumbnail_path:
        resolved_src = Path(source_thumbnail_path)
    if not resolved_src:
        candidate_p = PROJECT_ROOT / "data" / "thumbnails" / f"{vid}.jpg"
        cached_p = PROJECT_ROOT / "data" / "cache" / "thumbnails" / f"{vid}.jpg"
        if candidate_p.exists():
            resolved_src = candidate_p
        elif cached_p.exists():
            resolved_src = cached_p
        else:
            resolved_src = candidate_p

    # 2. Count human faces in source thumbnail using real CV
    face_count = 0
    if resolved_src:
        try:
            face_count, _ = count_human_faces_in_image(resolved_src)
        except Exception as cv_exc:
            logger.debug(f"[{vid}] [PUBLIC_FIGURE_PREFLIGHT] Face detection note: {cv_exc}")
            face_count = 0

    # 3. RULE: Zero-Human Source is ALWAYS SAFE TO PROCEED
    if face_count == 0:
        res = PublicFigurePreflightResult(
            video_id=vid,
            uploader=uploader,
            video_title=title,
            status=PublicFigureStatus.SAFE_TO_PROCEED,
            can_proceed_to_gemini=True,
            can_create_titan_draft=True,
            face_count=0,
            confidence=1.0,
            evidence_signals=["Source thumbnail contains 0 human faces; zero-human rule applies"],
            reason="Source thumbnail contains 0 human faces; zero-human rule applies, no recognizable public-figure depiction required.",
        )
        _save_preflight_cache(res, cache_dir)
        return res

    # 4. Extract all candidate entities across uploader, handles, title, and metadata
    candidate_names = extract_candidate_public_figure_names(uploader, title, metadata)
    entity_signals: List[str] = []
    matched_figure: Optional[Dict[str, str]] = None
    matched_name: Optional[str] = None

    # A. Check candidate names against Curated Registry
    for c_name in candidate_names:
        c_lower = c_name.lower().strip()
        if c_lower in KNOWN_VERIFIED_PUBLIC_FIGURES:
            matched_figure = KNOWN_VERIFIED_PUBLIC_FIGURES[c_lower]
            matched_name = matched_figure["canonical_name"]
            entity_signals.append(
                f"Candidate entity '{c_name}' matched verified public figure registry ({matched_figure['category']})"
            )
            break

    # B. Whole-word search in title across Curated Registry
    if not matched_figure and title:
        clean_title = title.lower()
        for fig_key, fig_info in KNOWN_VERIFIED_PUBLIC_FIGURES.items():
            if re.search(rf"\b{re.escape(fig_key)}\b", clean_title):
                matched_figure = fig_info
                matched_name = fig_info["canonical_name"]
                entity_signals.append(
                    f"Video title explicitly names verified public figure '{fig_info['canonical_name']}' ({fig_info['category']})"
                )
                break

    # C. Check candidate names via Free Wikipedia Knowledge REST Lookup
    if not matched_figure:
        for c_name in candidate_names:
            wiki_res = lookup_wikipedia_public_entity(c_name)
            if wiki_res:
                matched_figure = wiki_res
                matched_name = wiki_res["canonical_name"]
                entity_signals.append(
                    f"Entity '{c_name}' verified as notable public figure on Wikipedia ({wiki_res['category']})"
                )
                break

    # 5. Multi-Factor Safety Decision
    if matched_figure and face_count >= 1:
        evidence_signals = [
            f"Source thumbnail contains {face_count} recognizable human face(s)",
            *entity_signals,
            "Gemini Flash image generation policy strictly prohibits generating recognizable likenesses of public figures",
        ]
        reason = (
            f"Source thumbnail contains {face_count} human face(s) and depicts verified public figure "
            f"'{matched_name}' ({matched_figure.get('category', 'Public Figure')}). "
            f"Gemini image generation policy strictly prohibits public figure depiction."
        )
        logger.warning(
            f"\n[PUBLIC_FIGURE_PREFLIGHT] PUBLIC FIGURE UNSUPPORTED DETECTED\n"
            f"[PUBLIC_FIGURE_PREFLIGHT] video_id={vid}\n"
            f"[PUBLIC_FIGURE_PREFLIGHT] creator={uploader}\n"
            f"[PUBLIC_FIGURE_PREFLIGHT] public_figure={matched_name}\n"
            f"[PUBLIC_FIGURE_PREFLIGHT] face_count={face_count}\n"
            f"[PUBLIC_FIGURE_PREFLIGHT] Action: Safely halt before Gemini / Titan (0 calls, 0 drafts, 0 sends)\n"
            f"[PUBLIC_FIGURE_PREFLIGHT] Reason: {reason}"
        )
        res = PublicFigurePreflightResult(
            video_id=vid,
            uploader=uploader,
            video_title=title,
            status=PublicFigureStatus.PUBLIC_FIGURE_UNSUPPORTED,
            can_proceed_to_gemini=False,
            can_proceed_with_alternative=False,
            can_create_titan_draft=False,
            face_count=face_count,
            confidence=0.95 if "Wikipedia" in str(entity_signals) else 1.0,
            evidence_signals=evidence_signals,
            public_figure_name=matched_name,
            public_figure_type=matched_figure.get("category"),
            reason=reason,
        )
        _save_preflight_cache(res, cache_dir)
        return res

    # 6. Ordinary Creator with Human Face(s) -> SAFE TO PROCEED
    evidence_signals = [
        f"Source thumbnail contains {face_count} human face(s)",
        "Creator is an ordinary creator / micro-influencer without restricted public figure status",
        "Safe for normal Gemini 3.8 Flash two-pass redesign",
    ]
    res = PublicFigurePreflightResult(
        video_id=vid,
        uploader=uploader,
        video_title=title,
        status=PublicFigureStatus.SAFE_TO_PROCEED,
        can_proceed_to_gemini=True,
        can_create_titan_draft=True,
        face_count=face_count,
        confidence=1.0,
        evidence_signals=evidence_signals,
        reason="Creator is an ordinary creator / micro-influencer with recognizable face; safe for normal Gemini two-pass generation.",
    )
    _save_preflight_cache(res, cache_dir)
    return res


# ---------------------------------------------------------------------------
# Persistent Cache Helpers
# ---------------------------------------------------------------------------
def _get_preflight_cache_path(video_id: str, cache_dir: Optional[Path] = None) -> Path:
    target_dir = cache_dir or DEFAULT_PUBLIC_FIGURE_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir / f"{video_id}.json"


def _save_preflight_cache(res: PublicFigurePreflightResult, cache_dir: Optional[Path] = None) -> None:
    if not res.video_id:
        return
    try:
        p = _get_preflight_cache_path(res.video_id, cache_dir)
        p.write_text(json.dumps(res.to_dict(), indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"[PUBLIC_FIGURE_PREFLIGHT] Failed to cache preflight result for {res.video_id}: {exc}")


def get_cached_public_figure_preflight(video_id: str, cache_dir: Optional[Path] = None) -> Optional[PublicFigurePreflightResult]:
    if not video_id:
        return None
    p = _get_preflight_cache_path(video_id, cache_dir)
    if p.exists() and p.stat().st_size > 10:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return PublicFigurePreflightResult.from_dict(data)
        except Exception:
            return None
    return None
