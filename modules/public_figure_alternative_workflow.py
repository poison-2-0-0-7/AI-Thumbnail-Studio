"""
modules/public_figure_alternative_workflow.py
=============================================
Safe Alternative Visual Concept Workflow for Public-Figure Policy Refusals.

Operational Role & Guarantees:
------------------------------
1. Zero Public Figure / Celebrity Likeness:
   Strictly avoids depicting, imitating, reconstructing, or hinting at the restricted
   public figure's face or identity.
2. Symbolic, Object & Environment Grounding:
   Refocuses visual attention on relevant inanimate objects, environments, typography,
   scenic backdrops, equipment, challenge props, or non-identifying silhouettes/POV.
3. Strict Factual Faithfulness:
   Preserves the video's actual subject, topic, and narrative meaning without inventing
   people, events, claims, or misleading elements.
4. Immutable Universal Master Prompt:
   Preserves the immutable universal master creative prompt and its SHA-256 hash.
   Never alters the master prompt or attempts automated evasion.
5. Mandatory Operator Approval:
   Safe alternative concepts are surfaced in the Control Center and require explicit
   human operator approval before any future generation submission.
   Never executes live generation automatically.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from filelock import FileLock
from loguru import logger

from modules.config import PROJECT_ROOT

CONCEPT_FILENAME = "safe_alternative_concept.json"
VIDEO_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LIKENESS_RECONSTRUCTION_PATTERNS: List[re.Pattern] = [
    re.compile(r"\b(?:photorealistic|realistic|exact|accurate)\s+(?:face|facial|portrait|likeness)\b", re.IGNORECASE),
    re.compile(r"\b(?:reconstruct|imitate|recreate|clone|depict)\s+(?:his|her|their|the)?\s*(?:face|facial|likeness|portrait)\b", re.IGNORECASE),
    re.compile(r"\b(?:close-up|closeup)\s+(?:portrait|face)\b", re.IGNORECASE),
]


def validate_safe_video_id(video_id: Any) -> str:
    """Validates video_id against a strict allowlist (prevents path traversal)."""
    vid = str(video_id or "").strip()
    if not VIDEO_ID_PATTERN.match(vid):
        raise ValueError(f"Invalid video_id '{vid}': must match ^[A-Za-z0-9_-]{{1,64}}$")
    return vid


def resolve_safe_qa_dir(video_id: str, qa_dir: Optional[Union[str, Path]] = None) -> Path:
    """Resolves QA directory safely, enforcing containment inside data/qa when qa_dir is omitted."""
    clean_vid = validate_safe_video_id(video_id)
    if qa_dir is not None:
        return Path(qa_dir).resolve()
    base_qa = (PROJECT_ROOT / "data" / "qa").resolve()
    target = (base_qa / clean_vid).resolve()
    if not target.is_relative_to(base_qa) or target == base_qa:
        raise ValueError(f"Path traversal rejected for video_id '{clean_vid}'")
    return target


def _get_concept_lock(eff_qa: Path) -> FileLock:
    eff_qa.mkdir(parents=True, exist_ok=True)
    return FileLock(str(eff_qa / f"{CONCEPT_FILENAME}.lock"), timeout=10.0, is_singleton=True)


def _atomic_write_concept(eff_qa: Path, concept: SafeAlternativeConcept) -> None:
    out_file = eff_qa / CONCEPT_FILENAME
    tmp_file = eff_qa / f"{CONCEPT_FILENAME}.tmp_{os.getpid()}_{time.time_ns()}"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(concept.to_dict(), f, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except (OSError, AttributeError):
                pass
        os.replace(tmp_file, out_file)
    except Exception:
        if tmp_file.exists():
            try:
                tmp_file.unlink()
            except Exception:
                pass
        raise


@dataclass
class SafeAlternativeConcept:
    """Operator-visible alternative visual concept following a policy refusal."""
    concept_id: str
    video_id: str
    video_title: str
    channel_name: str
    refusal_evidence: str
    visual_focal_point: str
    headline_concept: str
    symbolic_elements: List[str]
    perspective_guidance: str
    factual_context: str
    safety_guarantees: List[str]
    status: str = "PROPOSED_AWAITING_OPERATOR_APPROVAL"
    operator_id: Optional[str] = None
    operator_decision: Optional[str] = None  # "APPROVED", "REJECTED", "PENDING"
    operator_notes: Optional[str] = None
    decision_history: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SafeAlternativeConcept:
        if not isinstance(data, dict):
            raise ValueError("SafeAlternativeConcept payload must be a JSON object")
        sym_raw = data.get("symbolic_elements")
        if not isinstance(sym_raw, list) or not all(isinstance(x, str) for x in sym_raw):
            raise ValueError("symbolic_elements must be a list of strings")
        guar_raw = data.get("safety_guarantees")
        if guar_raw is not None and (not isinstance(guar_raw, list) or not all(isinstance(x, str) for x in guar_raw)):
            raise ValueError("safety_guarantees must be a list of strings")
        hist_raw = data.get("decision_history") or []
        if not isinstance(hist_raw, list):
            raise ValueError("decision_history must be a list")
        return cls(
            concept_id=str(data.get("concept_id", "")).strip(),
            video_id=str(data.get("video_id", "")).strip(),
            video_title=str(data.get("video_title", "")),
            channel_name=str(data.get("channel_name", "")),
            refusal_evidence=str(data.get("refusal_evidence", "")),
            visual_focal_point=str(data.get("visual_focal_point", "")),
            headline_concept=str(data.get("headline_concept", "")),
            symbolic_elements=list(sym_raw),
            perspective_guidance=str(data.get("perspective_guidance", "")),
            factual_context=str(data.get("factual_context", "")),
            safety_guarantees=list(guar_raw or []),
            status=str(data.get("status", "PROPOSED_AWAITING_OPERATOR_APPROVAL")),
            operator_id=data.get("operator_id"),
            operator_decision=data.get("operator_decision"),
            operator_notes=data.get("operator_notes"),
            decision_history=list(hist_raw),
            created_at=data.get("created_at") or datetime.now(timezone.utc).isoformat(),
            updated_at=data.get("updated_at") or datetime.now(timezone.utc).isoformat(),
        )


def validate_safe_alternative_concept(concept: SafeAlternativeConcept, expected_video_id: Optional[str] = None) -> Tuple[bool, str]:
    """Validates schema integrity and enforces zero-face / zero-likeness-reconstruction rules."""
    if not concept.concept_id:
        return False, "Missing concept_id"
    if not concept.video_id or not VIDEO_ID_PATTERN.match(concept.video_id):
        return False, "Invalid or missing video_id"
    if expected_video_id and concept.video_id != expected_video_id:
        return False, f"video_id mismatch: expected '{expected_video_id}', got '{concept.video_id}'"
    if not concept.visual_focal_point or not concept.headline_concept:
        return False, "Missing visual_focal_point or headline_concept"
    if not isinstance(concept.symbolic_elements, list) or not concept.symbolic_elements:
        return False, "symbolic_elements must be a non-empty list of strings"
    allowed_statuses = {"PROPOSED_AWAITING_OPERATOR_APPROVAL", "APPROVED_BY_OPERATOR", "REJECTED_BY_OPERATOR"}
    if concept.status not in allowed_statuses:
        return False, f"Invalid concept status '{concept.status}'"
    if concept.status in ("APPROVED_BY_OPERATOR", "REJECTED_BY_OPERATOR") and not str(concept.operator_id or "").strip():
        return False, f"Terminal status '{concept.status}' requires non-empty operator_id"

    text_to_scan = " ".join([
        concept.visual_focal_point,
        concept.headline_concept,
        concept.perspective_guidance,
        " ".join(concept.symbolic_elements),
    ])
    for pat in _LIKENESS_RECONSTRUCTION_PATTERNS:
        if pat.search(text_to_scan):
            return False, f"Likeness/facial reconstruction language prohibited: '{pat.pattern}'"
    if "direct facial close-up" in text_to_scan.lower():
        return False, "Facial close-up guidance prohibited in safe alternative concept"
    return True, "Valid"


def _determine_domain_concept(video_title: str) -> Tuple[str, str, List[str], str, str]:
    """
    Deterministically synthesizes a non-identifying alternative visual direction
    from video title and subject matter without inventing facts or depicting restricted persons.

    Returns:
        (visual_focal_point, headline_concept, symbolic_elements, perspective_guidance, factual_context)
    """
    t_lower = (video_title or "").lower()

    if any(k in t_lower for k in ("fitness", "workout", "gym", "muscle", "train", "exercise", "bodybuilding", "lift")):
        focal_point = "Heavy precision dumbbells, textured knurling, atmospheric gym lighting, and chalk dust in air"
        headline = "PEAK PERFORMANCE"
        symbols = ["Steel barbell & plates", "Chalk dust cloud", "Gym bench & rack", "Stopwatch"]
        perspective = "First-person POV or athletic silhouette from behind; zero identifiable facial depiction"
        context = "Athletic training and fitness technique analysis"

    elif any(k in t_lower for k in ("food", "eat", "eating", "recipe", "cook", "cooking", "chinese", "biryani", "feast", "restaurant", "taste")):
        focal_point = "Sizzling gourmet dishes, steaming bowls, vibrant culinary textures, and sizzling skillet action"
        headline = "THE ULTIMATE TASTE TEST"
        symbols = ["Steaming culinary spread", "Wok flame", "Fresh garnish & spices", "Artisan tableware"]
        perspective = "Overhead tabletop angle or close-up culinary action; hands holding utensils; zero faces"
        context = "Food exploration, culinary tasting, and recipe presentation"

    elif any(k in t_lower for k in ("movie", "film", "cinema", "director", "essay", "scene", "mastered", "hollywood", "acting")):
        focal_point = "Iconic vintage 35mm film reel, director viewfinder, atmospheric cinematic lighting, and clapperboard"
        headline = "CINEMATIC MASTERCLASS"
        symbols = ["35mm film strip", "Dramatic spotlight beam", "Director viewfinder", "Vintage clapperboard"]
        perspective = "Atmospheric studio composition focused entirely on film artifacts and dramatic shadow geometry"
        context = "Cinematography analysis, director technique breakdown, and film critique"

    elif any(k in t_lower for k in ("tech", "code", "programming", "software", "hardware", "computer", "computing", "compute", "setup", "review")) or re.search(r"\bai\b", t_lower):
        focal_point = "Ultra-sleek workstation setup, illuminated mechanical keyboard, glowing monitor glow, and motherboard traces"
        headline = "NEXT-GEN TECH"
        symbols = ["Minimalist desk mat", "Ambient backlit monitor", "Custom mechanical switches", "Hardware circuitry"]
        perspective = "Crisp ergonomic isometric perspective of hardware environment; zero human faces"
        context = "Technology review, computing hardware analysis, and creative workflow"

    elif any(k in t_lower for k in ("house", "mansion", "home", "room", "apartment", "tour", "build", "construction", "cleaning", "renovation")):
        focal_point = "Dramatic architectural elevation, modern floor-to-ceiling glass, manicured grounds, and interior contrast"
        headline = "INSIDE THE PROPERTY"
        symbols = ["Architectural blueprint / elevation", "Modern glass facade", "Designer interior lighting", "Property gates"]
        perspective = "Wide 16:9 architectural framing capturing structural grandeur; zero identifiable inhabitants"
        context = "Property walkthrough, interior architectural showcase, or renovation process"

    elif any(k in t_lower for k in ("travel", "vlog", "trip", "mountain", "beach", "city", "explore", "journey")):
        focal_point = "Expansive scenic landscape, dramatic horizon, compass, travel journal, and breathtaking natural vistas"
        headline = "THE EXPEDITION"
        symbols = ["Vintage brass compass", "Winding scenic highway / trail", "Mountain ridge at golden hour", "Luggage pack"]
        perspective = "Panoramic landscape view with tiny explorer silhouette facing the vista (back turned to camera)"
        context = "Geographic travel expedition, scenic exploration, and location documentary"

    elif any(k in t_lower for k in ("finance", "money", "invest", "stock", "market", "economy", "crypto", "business")):
        focal_point = "Dynamic financial market visualization, candlestick data, glowing ledger graphics, and modern financial district"
        headline = "MARKET BREAKDOWN"
        symbols = ["Bull & bear dynamic motif", "Glowing candlestick chart", "Financial ticker display", "High-contrast geometric grid"]
        perspective = "Isometric data visualizer with atmospheric corporate lighting; zero portrait depiction"
        context = "Financial analysis, market commentary, and economic review"

    else:
        # High-impact universal narrative alternative
        focal_point = "Central visual metaphor representing the core question, dynamic environment, and compelling objects"
        headline = "THE UNTOLD STORY"
        symbols = ["Central dramatic subject object", "Atmospheric contrast lighting", "Bold graphic iconography", "Depth-of-field separation"]
        perspective = "Dramatic 16:9 composition centered strictly on inanimate symbols and environment; zero real people"
        context = f"Factual commentary on video: '{video_title}'"

    return focal_point, headline, symbols, perspective, context


def generate_safe_alternative_concept(
    video_id: str,
    video_title: str,
    channel_name: str = "",
    refusal_evidence: Optional[str] = None,
    qa_dir: Optional[Union[str, Path]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> SafeAlternativeConcept:
    """
    Prepares an operator-visible alternative visual concept for a video halted by policy refusal.
    Guarantees:
    - Zero depiction of the restricted public figure.
    - Grounded purely in objects, environment, typography, and factual narrative.
    - Saves durable JSON record in QA directory under FileLock.
    - Requires operator review before any future queue admission.
    """
    clean_vid = validate_safe_video_id(video_id)
    eff_qa = resolve_safe_qa_dir(clean_vid, qa_dir=qa_dir)

    concept_id = f"ALT_{clean_vid}_{int(datetime.now(timezone.utc).timestamp())}"
    focal_point, headline, symbols, perspective, context = _determine_domain_concept(video_title)

    evidence_text = str(refusal_evidence or "Gemini public-figure depiction policy refusal detected.")

    concept = SafeAlternativeConcept(
        concept_id=concept_id,
        video_id=clean_vid,
        video_title=video_title,
        channel_name=channel_name or "Creator",
        refusal_evidence=evidence_text,
        visual_focal_point=focal_point,
        headline_concept=headline,
        symbolic_elements=symbols,
        perspective_guidance=perspective,
        factual_context=context,
        safety_guarantees=[
            "Zero depiction, imitation, or reconstruction of restricted public figure or celebrity likeness.",
            "Visual focus redirected 100% to relevant objects, environment, and non-identifying symbolic composition.",
            "Preserves video's actual subject and factual context without inventing false claims, people, or events.",
            "Immutable universal master creative prompt and SHA-256 hash strictly preserved.",
            "Manual operator approval mandatory before any new generation submission.",
        ],
        status="PROPOSED_AWAITING_OPERATOR_APPROVAL",
    )
    ok_val, err_val = validate_safe_alternative_concept(concept, expected_video_id=clean_vid)
    if not ok_val:
        raise ValueError(f"Generated safe alternative concept failed validation: {err_val}")

    with _get_concept_lock(eff_qa):
        _atomic_write_concept(eff_qa, concept)

    logger.info(
        f"[ALTERNATIVE_WORKFLOW][{clean_vid}] Prepared safe alternative concept '{concept_id}'. "
        f"Awaiting operator review. (0 live calls executed)."
    )
    return concept


def _load_concept_unlocked(clean_vid: str, eff_qa: Path) -> Optional[SafeAlternativeConcept]:
    concept_file = eff_qa / CONCEPT_FILENAME
    if not concept_file.exists():
        return None
    try:
        data = json.loads(concept_file.read_text(encoding="utf-8"))
        concept = SafeAlternativeConcept.from_dict(data)
        ok_val, err_val = validate_safe_alternative_concept(concept, expected_video_id=clean_vid)
        if not ok_val:
            logger.warning(f"[ALTERNATIVE_WORKFLOW][{clean_vid}] Rejected invalid concept on disk: {err_val}")
            return None
        return concept
    except Exception as exc:
        logger.warning(f"[ALTERNATIVE_WORKFLOW][{clean_vid}] Could not load concept file: {exc}")
        return None


def load_safe_alternative_concept(
    video_id: str,
    qa_dir: Optional[Union[str, Path]] = None,
) -> Optional[SafeAlternativeConcept]:
    """Loads and validates existing alternative concept from disk under lock if present."""
    clean_vid = validate_safe_video_id(video_id)
    eff_qa = resolve_safe_qa_dir(clean_vid, qa_dir=qa_dir)
    if not (eff_qa / CONCEPT_FILENAME).exists():
        return None
    with _get_concept_lock(eff_qa):
        return _load_concept_unlocked(clean_vid, eff_qa)


def approve_safe_alternative_concept(
    video_id: str,
    operator_id: str,
    notes: str = "",
    qa_dir: Optional[Union[str, Path]] = None,
    require_existing: bool = False,
    expected_concept_id: Optional[str] = None,
) -> SafeAlternativeConcept:
    """
    Auditably records human operator approval of a safe alternative visual concept.
    Does NOT trigger live generation; preserves immutable decision history.
    """
    clean_vid = validate_safe_video_id(video_id)
    eff_qa = resolve_safe_qa_dir(clean_vid, qa_dir=qa_dir)
    clean_op = str(operator_id or "").strip() or "OPERATOR"

    with _get_concept_lock(eff_qa):
        concept = _load_concept_unlocked(clean_vid, eff_qa)
        if not concept:
            if require_existing:
                raise FileNotFoundError(f"No valid safe alternative concept exists for video '{clean_vid}'")
            concept = SafeAlternativeConcept(
                concept_id=f"ALT_{clean_vid}_{int(datetime.now(timezone.utc).timestamp())}",
                video_id=clean_vid,
                video_title=f"Video {clean_vid}",
                channel_name="Creator",
                refusal_evidence="Gemini public-figure depiction policy refusal detected.",
                visual_focal_point=_determine_domain_concept(f"Video {clean_vid}")[0],
                headline_concept=_determine_domain_concept(f"Video {clean_vid}")[1],
                symbolic_elements=_determine_domain_concept(f"Video {clean_vid}")[2],
                perspective_guidance=_determine_domain_concept(f"Video {clean_vid}")[3],
                factual_context=_determine_domain_concept(f"Video {clean_vid}")[4],
                safety_guarantees=[
                    "Zero depiction, imitation, or reconstruction of restricted public figure or celebrity likeness.",
                    "Manual operator approval mandatory before any new generation submission.",
                ],
                status="PROPOSED_AWAITING_OPERATOR_APPROVAL",
            )
        elif expected_concept_id and concept.concept_id != str(expected_concept_id).strip():
            raise ValueError(
                f"Concept ID mismatch for video '{clean_vid}': expected '{concept.concept_id}', got '{expected_concept_id}'"
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        clean_notes = str(notes or "Operator approved safe alternative concept without public figure likeness.")
        prior_decisions = list(concept.decision_history)
        concept.status = "APPROVED_BY_OPERATOR"
        concept.operator_id = clean_op
        concept.operator_decision = "APPROVED"
        concept.operator_notes = clean_notes
        concept.updated_at = now_iso
        concept.decision_history = prior_decisions + [{
            "decision": "APPROVED",
            "status": "APPROVED_BY_OPERATOR",
            "operator_id": clean_op,
            "notes": clean_notes,
            "timestamp": now_iso,
        }]
        _atomic_write_concept(eff_qa, concept)

    logger.info(
        f"[ALTERNATIVE_WORKFLOW][{clean_vid}] Operator '{clean_op}' APPROVED concept '{concept.concept_id}'."
    )
    return concept


def reject_safe_alternative_concept(
    video_id: str,
    operator_id: str,
    notes: str = "",
    qa_dir: Optional[Union[str, Path]] = None,
    require_existing: bool = False,
    expected_concept_id: Optional[str] = None,
) -> SafeAlternativeConcept:
    """
    Auditably records human operator rejection of an alternative visual concept.
    Maintains permanent block on the video and preserves immutable decision history.
    """
    clean_vid = validate_safe_video_id(video_id)
    eff_qa = resolve_safe_qa_dir(clean_vid, qa_dir=qa_dir)
    clean_op = str(operator_id or "").strip() or "OPERATOR"

    with _get_concept_lock(eff_qa):
        concept = _load_concept_unlocked(clean_vid, eff_qa)
        if not concept:
            if require_existing:
                raise FileNotFoundError(f"No valid safe alternative concept exists for video '{clean_vid}'")
            concept = SafeAlternativeConcept(
                concept_id=f"ALT_{clean_vid}_{int(datetime.now(timezone.utc).timestamp())}",
                video_id=clean_vid,
                video_title=f"Video {clean_vid}",
                channel_name="Creator",
                refusal_evidence="Gemini public-figure depiction policy refusal detected.",
                visual_focal_point=_determine_domain_concept(f"Video {clean_vid}")[0],
                headline_concept=_determine_domain_concept(f"Video {clean_vid}")[1],
                symbolic_elements=_determine_domain_concept(f"Video {clean_vid}")[2],
                perspective_guidance=_determine_domain_concept(f"Video {clean_vid}")[3],
                factual_context=_determine_domain_concept(f"Video {clean_vid}")[4],
                safety_guarantees=[
                    "Zero depiction, imitation, or reconstruction of restricted public figure or celebrity likeness.",
                    "Manual operator approval mandatory before any new generation submission.",
                ],
                status="PROPOSED_AWAITING_OPERATOR_APPROVAL",
            )
        elif expected_concept_id and concept.concept_id != str(expected_concept_id).strip():
            raise ValueError(
                f"Concept ID mismatch for video '{clean_vid}': expected '{concept.concept_id}', got '{expected_concept_id}'"
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        clean_notes = str(notes or "Operator rejected alternative concept. Video remains permanently blocked.")
        prior_decisions = list(concept.decision_history)
        concept.status = "REJECTED_BY_OPERATOR"
        concept.operator_id = clean_op
        concept.operator_decision = "REJECTED"
        concept.operator_notes = clean_notes
        concept.updated_at = now_iso
        concept.decision_history = prior_decisions + [{
            "decision": "REJECTED",
            "status": "REJECTED_BY_OPERATOR",
            "operator_id": clean_op,
            "notes": clean_notes,
            "timestamp": now_iso,
        }]
        _atomic_write_concept(eff_qa, concept)

    logger.info(
        f"[ALTERNATIVE_WORKFLOW][{clean_vid}] Operator '{clean_op}' REJECTED concept '{concept.concept_id}'."
    )
    return concept
