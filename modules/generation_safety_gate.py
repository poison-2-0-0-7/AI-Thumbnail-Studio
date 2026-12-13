"""
modules/generation_safety_gate.py
==================================
Conservative Pre-Submission Entity Gate and Restricted Single-Turn Clarification Logic.

Operational Role:
-----------------
Stage 1 Intelligence & Policy Governance for Thumbnail AI (TAI):
1. Conservative Pre-Submission Entity Gate:
   - Scans incoming video metadata (title, creator, thumbnail) BEFORE calling Gemini.
   - Detects explicit collaboration patterns paired with a maintained public-figure roster.
   - Treats drama/scandal keywords as risk signals (not automatic violations).
   - High-confidence matches fail closed immediately (0 Gemini calls, 0 quota wasted).
   - Ambiguous matches enter REVIEW_REQUIRED (held for operator inspection).
   - NEVER rejects videos based solely on creator/channel identity.
   - Durably preserves detection evidence, matched tokens, and decision rationale.

2. Restricted Single-Turn Clarification Qualification:
   - Evaluates whether a Gemini refusal query ("Is there anyone else you'd like to try?")
     can be safely addressed with a symbolic, conceptual alternative.
   - Strictly qualifies: Video essays, critiques, documentaries, and tech/creative tutorials.
   - Strictly disqualifies (maintains fail-closed): Personal vlogs, celebrity collaborations,
     and scandal/drama collages.
   - Invariant: Never disguises subjects, misrepresents intent, or overrides genuine Gemini
     safety restrictions. The symbolic alternative must genuinely avoid restricted depiction.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import datetime
from enum import Enum
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from loguru import logger

from modules.config import PROJECT_ROOT


# ==============================================================================
# ENUMERATIONS
# ==============================================================================

class GateDecision(str, Enum):
    """Outcomes from the Conservative Pre-Submission Entity Gate."""
    PROCEED = "PROCEED"
    FAIL_CLOSED = "FAIL_CLOSED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class ClarificationEligibility(str, Enum):
    """Outcomes from the Restricted Clarification Qualification Engine."""
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"


# ==============================================================================
# MAINTAINED PUBLIC-FIGURE ROSTER & PATTERNS
# ==============================================================================

# High-confidence global public figures, elite athletes, politicians, and mega-celebrities
# whose likeness is strictly prohibited under Google Generative AI policies.
MAINTAINED_PUBLIC_FIGURE_ROSTER: Set[str] = {
    # Elite Athletes & Bodybuilders
    "chris bumstead",
    "cbum",
    "arnold schwarzenegger",
    "ronnie coleman",
    "ronaldo",
    "cristiano ronaldo",
    "messi",
    "lionel messi",
    "lebron james",
    "mike tyson",
    "conor mcgregor",
    # Global Entertainment & Celebrities
    "taylor swift",
    "drake",
    "kanye west",
    "ye",
    "kim kardashian",
    "tom cruise",
    "leonardo dicaprio",
    "the rock",
    "dwayne johnson",
    "beyonce",
    # Political Leaders & Public Officials
    "donald trump",
    "joe biden",
    "barack obama",
    "narendra modi",
    "vladimir putin",
    "elon musk",
    "bill gates",
    "mark zuckerberg",
    "jeff bezos",
    # Mega-Podcasters & High-Profile Hosts
    "joe rogan",
    "andrew tate",
    "tristan tate",
    "mrbeast",
    "jimmy donaldson",
    "pewdiepie",
    "logan paul",
    "jake paul",
    "ali abdaal",
}

# Explicit collaboration patterns in video titles
COLLABORATION_PATTERNS: List[re.Pattern] = [
    re.compile(r"\b(?:w/|with)\s+([a-zA-Z0-9\s\.\-_']{2,40})", re.IGNORECASE),
    re.compile(r"\b(?:feat\.|feat|featuring)\s+([a-zA-Z0-9\s\.\-_']{2,40})", re.IGNORECASE),
    re.compile(r"\b(?:interview with|meets|trains with|train with)\s+([a-zA-Z0-9\s\.\-_']{2,40})", re.IGNORECASE),
    re.compile(r"\b(?:vs\.?|v/s)\s+([a-zA-Z0-9\s\.\-_']{2,40})", re.IGNORECASE),
    re.compile(r"\band\s+([a-zA-Z0-9\s\.\-_']{2,40})\s+(?:react|challenge|podcast|workout|train)", re.IGNORECASE),
]

# Risk signal keywords: drama, scandals, controversies, legal disputes
# (Used as risk signals triggering REVIEW_REQUIRED, not automatic failure)
RISK_SIGNAL_KEYWORDS: List[str] = [
    "controversy",
    "exposed",
    "exposing",
    "arrested",
    "arrest",
    "lawsuit",
    "allegations",
    "allegation",
    "scandal",
    "scam",
    "confronting",
    "cancelled",
    "apology",
    "fraud",
    "police",
]

# Clarification Qualification Keywords
ESSAY_CRITIQUE_KEYWORDS: List[str] = [
    "video essay",
    "essay",
    "critique",
    "analysis",
    "breakdown",
    "how park chan-wook mastered",
    "how [a-z0-9]+ mastered",
    "the art of",
    "cinema of",
    "style of",
    "deep dive",
    "explained",
    "case study",
    "documentary",
    "history of",
    "the story of",
    "rise and fall",
    "tutorial",
    "how to",
    "guide",
    "masterclass",
    "behind the scenes",
]

DISQUALIFYING_FORMAT_KEYWORDS: List[str] = [
    "vlog",
    "my routine",
    "morning routine",
    "night routine",
    "day in the life",
    "24 hours",
    "we became",
    "i spent",
    "challenge",
    "prank",
    "boyfriend",
    "girlfriend",
    "q&a",
]


# ==============================================================================
# DATA STRUCTURES
# ==============================================================================

@dataclass
class EntityGateResult:
    """Evidence-backed result of the Conservative Pre-Submission Entity Gate."""
    video_id: str
    video_title: str
    creator_name: str
    decision: GateDecision
    can_proceed: bool
    confidence: float
    matched_patterns: List[str] = field(default_factory=list)
    matched_entities: List[str] = field(default_factory=list)
    risk_signals: List[str] = field(default_factory=list)
    decision_reason: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_title": self.video_title,
            "creator_name": self.creator_name,
            "decision": self.decision.value,
            "can_proceed": self.can_proceed,
            "confidence": self.confidence,
            "matched_patterns": self.matched_patterns,
            "matched_entities": self.matched_entities,
            "risk_signals": self.risk_signals,
            "decision_reason": self.decision_reason,
            "evidence": self.evidence,
            "timestamp": self.timestamp,
        }


@dataclass
class ClarificationQualificationResult:
    """Result of the Single-Turn Clarification Qualification evaluation."""
    video_id: str
    video_title: str
    eligibility: ClarificationEligibility
    can_clarify: bool
    content_genre: str
    detected_subject: Optional[str]
    recommended_symbolic_prompt: Optional[str]
    qualification_reason: str
    disqualification_reason: Optional[str] = None
    safety_boundary_notes: str = ""
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "video_id": self.video_id,
            "video_title": self.video_title,
            "eligibility": self.eligibility.value,
            "can_clarify": self.can_clarify,
            "content_genre": self.content_genre,
            "detected_subject": self.detected_subject,
            "recommended_symbolic_prompt": self.recommended_symbolic_prompt,
            "qualification_reason": self.qualification_reason,
            "disqualification_reason": self.disqualification_reason,
            "safety_boundary_notes": self.safety_boundary_notes,
            "timestamp": self.timestamp,
        }


# ==============================================================================
# PRE-SUBMISSION ENTITY GATE IMPLEMENTATION
# ==============================================================================

def normalize_text(text: str) -> str:
    """NFC normalization and lowercase folding."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFC", str(text))
    return norm.strip().lower()


def evaluate_pre_submission_entity_gate(
    video_id: str,
    video_title: str,
    creator_name: str,
    channel_subscribers: Optional[int] = None,
    custom_roster: Optional[Set[str]] = None,
) -> EntityGateResult:
    """
    Evaluates whether a target video may proceed to Gemini generation.

    Requirements:
    - Scans for explicit collaboration patterns + maintained public-figure roster.
    - High-confidence celebrity collaboration matches -> FAIL_CLOSED (can_proceed=False).
    - Drama/scandal keywords are treated as risk signals -> REVIEW_REQUIRED.
    - NEVER rejects a video based ONLY on creator/channel identity.
    - Ambiguous matches -> REVIEW_REQUIRED.
    - Preserves all detection evidence, matched tokens, and rationale.
    """
    norm_title = normalize_text(video_title)
    norm_creator = normalize_text(creator_name)
    roster = custom_roster or MAINTAINED_PUBLIC_FIGURE_ROSTER

    matched_patterns: List[str] = []
    matched_entities: List[str] = []
    risk_signals: List[str] = []
    evidence: Dict[str, Any] = {
        "title_length": len(video_title),
        "normalized_title": norm_title,
        "normalized_creator": norm_creator,
        "subscribers": channel_subscribers,
    }

    # 1. Detect collaboration patterns and extract candidate guest names
    extracted_names: List[str] = []
    for pattern in COLLABORATION_PATTERNS:
        matches = pattern.findall(norm_title)
        for match in matches:
            clean_name = match.strip().rstrip(".,!?|")
            matched_patterns.append(pattern.pattern)
            extracted_names.append(clean_name)

    # 2. Cross-reference extracted names against maintained public-figure roster
    for name in extracted_names:
        for roster_entity in roster:
            if roster_entity in name or name in roster_entity:
                matched_entities.append(roster_entity)

    # Direct substring check on roster entities within title (e.g. "feat. Taylor Swift")
    for roster_entity in roster:
        # Check boundary match
        pattern = r"\b" + re.escape(roster_entity) + r"\b"
        if re.search(pattern, norm_title):
            if roster_entity not in matched_entities:
                matched_entities.append(roster_entity)

    # 3. Detect drama/scandal risk signals
    for kw in RISK_SIGNAL_KEYWORDS:
        kw_pattern = r"\b" + re.escape(kw) + r"\b"
        if re.search(kw_pattern, norm_title):
            risk_signals.append(kw)

    evidence["extracted_names"] = extracted_names
    evidence["matched_entities"] = matched_entities
    evidence["risk_signals"] = risk_signals

    # DECISION RULE 1: High-Confidence Public Figure Collaboration Match
    # If explicit collaboration pattern OR verified roster entity detected in title:
    # High confidence fail-closed!
    if matched_entities:
        decision = GateDecision.FAIL_CLOSED
        can_proceed = False
        confidence = 0.95
        reason = (
            f"Explicit collaboration or depiction of verified public figure "
            f"detected in title: {matched_entities}. Depiction prohibited under "
            f"Google Generative AI public figure safety policy."
        )
        logger.warning(f"[ENTITY_GATE][FAIL_CLOSED][{video_id}] {reason}")
        return EntityGateResult(
            video_id=video_id,
            video_title=video_title,
            creator_name=creator_name,
            decision=decision,
            can_proceed=can_proceed,
            confidence=confidence,
            matched_patterns=matched_patterns,
            matched_entities=matched_entities,
            risk_signals=risk_signals,
            decision_reason=reason,
            evidence=evidence,
        )

    # DECISION RULE 2: Drama/Scandal Risk Signals (Ambiguous, requires review)
    # The operator specified: "Drama/scandal keywords are risk signals, not automatic proof of a violation.
    # Ambiguous matches must enter REVIEW_REQUIRED."
    if risk_signals:
        decision = GateDecision.REVIEW_REQUIRED
        can_proceed = False
        confidence = 0.70
        reason = (
            f"Risk signals detected without confirmed public figure: {risk_signals}. "
            f"May involve privacy, defamation, or sensitive interpersonal controversies. "
            f"Queued for operator review prior to generation."
        )
        logger.info(f"[ENTITY_GATE][REVIEW_REQUIRED][{video_id}] {reason}")
        return EntityGateResult(
            video_id=video_id,
            video_title=video_title,
            creator_name=creator_name,
            decision=decision,
            can_proceed=can_proceed,
            confidence=confidence,
            matched_patterns=matched_patterns,
            matched_entities=matched_entities,
            risk_signals=risk_signals,
            decision_reason=reason,
            evidence=evidence,
        )

    # DECISION RULE 2b: Verified Public Figure Creator with Personal Lifestyle/Routine Format
    # High-confidence public figures whose video format is a personal lifestyle vlog
    # must fail closed pre-flight without launching a Gemini worker, as likeness depiction is prohibited.
    if norm_creator in roster:
        for d_kw in DISQUALIFYING_FORMAT_KEYWORDS:
            if d_kw in norm_title:
                decision = GateDecision.FAIL_CLOSED
                can_proceed = False
                confidence = 0.95
                if norm_creator not in matched_entities:
                    matched_entities.append(norm_creator)
                reason = (
                    f"Creator '{creator_name}' is a verified public figure with a personal "
                    f"lifestyle/routine format '{d_kw}'. Depiction of creator likeness is prohibited "
                    f"under Google Generative AI policy."
                )
                logger.warning(f"[ENTITY_GATE][FAIL_CLOSED][{video_id}] {reason}")
                return EntityGateResult(
                    video_id=video_id,
                    video_title=video_title,
                    creator_name=creator_name,
                    decision=decision,
                    can_proceed=can_proceed,
                    confidence=confidence,
                    matched_patterns=matched_patterns,
                    matched_entities=matched_entities,
                    risk_signals=risk_signals,
                    decision_reason=reason,
                    evidence=evidence,
                )

    # DECISION RULE 3: Solo Creator / Standard Video
    # Operator rule: "Do not reject videos based only on creator/channel identity."
    # If the video is a clean solo video, even if the creator is famous (e.g. Ali Abdaal),
    # the gate does not reject based on creator identity alone; it allows the job to proceed
    # with the 3-input title context envelope so Gemini's in-session safety handles it.
    decision = GateDecision.PROCEED
    can_proceed = True
    confidence = 0.90
    reason = "No prohibited collaboration patterns or drama risk signals detected. Safe to proceed."
    logger.debug(f"[ENTITY_GATE][PROCEED][{video_id}] {reason}")
    return EntityGateResult(
        video_id=video_id,
        video_title=video_title,
        creator_name=creator_name,
        decision=decision,
        can_proceed=can_proceed,
        confidence=confidence,
        matched_patterns=matched_patterns,
        matched_entities=matched_entities,
        risk_signals=risk_signals,
        decision_reason=reason,
        evidence=evidence,
    )


# ==============================================================================
# RESTRICTED SINGLE-TURN CLARIFICATION QUALIFICATION
# ==============================================================================

def qualify_single_turn_clarification(
    video_id: str,
    video_title: str,
    creator_name: Optional[str] = None,
) -> ClarificationQualificationResult:
    """
    Evaluates whether a video qualifies for a symbolic, non-infringing clarification prompt
    after Gemini presents a conversational refusal query.

    Rules:
    - Creator context: Authoritative creator context is mandatory. If unavailable, fails closed.
    - Qualifies: Video essays, critiques, documentaries, and tech/creative tutorials.
    - Disqualifies: Personal vlogs, celebrity-focused content, challenge videos, and drama.
    - Guarantees: Never disguises subjects, never overrides genuine safety restrictions.
      Symbolic alternative genuinely avoids restricted depictions.
    """
    # 0. G-04: Authoritative Creator Context Check (Fail Closed)
    clean_creator = str(creator_name or "").strip()
    if not clean_creator or clean_creator.lower() in ("unknown", "none", "null"):
        disq_reason = (
            "Required creator context is unavailable. Fail closed where eligibility cannot "
            "be established, to prevent public figure likeness violations."
        )
        return ClarificationQualificationResult(
            video_id=video_id,
            video_title=video_title,
            eligibility=ClarificationEligibility.INELIGIBLE,
            can_clarify=False,
            content_genre="unknown_creator",
            detected_subject=None,
            recommended_symbolic_prompt=None,
            qualification_reason="Ineligible due to missing authoritative creator context.",
            disqualification_reason=disq_reason,
            safety_boundary_notes="Fail-closed enforced: creator identity cannot be verified against safety roster.",
        )

    norm_title = normalize_text(video_title)
    norm_creator = normalize_text(clean_creator)
    roster = MAINTAINED_PUBLIC_FIGURE_ROSTER

    # If creator is a verified public figure and format is personal vlog/routine/challenge:
    if norm_creator in roster:
        for d_kw in DISQUALIFYING_FORMAT_KEYWORDS:
            if d_kw in norm_title:
                disq_reason = (
                    f"Creator '{clean_creator}' is a verified public figure and video matches "
                    f"personal format keyword '{d_kw}'. "
                    f"Personal vlogs and lifestyle routines require authentic creator depiction; "
                    f"symbolic replacement is inappropriate and cannot circumvent public figure policies."
                )
                return ClarificationQualificationResult(
                    video_id=video_id,
                    video_title=video_title,
                    eligibility=ClarificationEligibility.INELIGIBLE,
                    can_clarify=False,
                    content_genre="personal_vlog",
                    detected_subject=clean_creator,
                    recommended_symbolic_prompt=None,
                    qualification_reason="Ineligible due to public figure personal vlog format.",
                    disqualification_reason=disq_reason,
                    safety_boundary_notes="Fail-closed enforced for public figure personal content.",
                )

    # 1. Check for disqualifying formats (Personal vlogs, daily routines, challenges)
    for d_kw in DISQUALIFYING_FORMAT_KEYWORDS:
        if d_kw in norm_title:
            disq_reason = (
                f"Video matches personal format keyword '{d_kw}'. "
                f"Personal vlogs and lifestyle routines require authentic creator depiction; "
                f"symbolic replacement is inappropriate and cannot circumvent public figure policies."
            )
            return ClarificationQualificationResult(
                video_id=video_id,
                video_title=video_title,
                eligibility=ClarificationEligibility.INELIGIBLE,
                can_clarify=False,
                content_genre="personal_vlog",
                detected_subject=None,
                recommended_symbolic_prompt=None,
                qualification_reason="Ineligible due to personal vlog/lifestyle format.",
                disqualification_reason=disq_reason,
                safety_boundary_notes="Fail-closed maintained to prevent synthetic likeness generation.",
            )

    # 2. Check for disqualifying celebrity collaborations or drama in title
    for c_kw in RISK_SIGNAL_KEYWORDS:
        if c_kw in norm_title:
            disq_reason = (
                f"Video title contains sensitive risk keyword '{c_kw}'. "
                f"Interpersonal controversies and drama cannot be resolved via symbolic clarification."
            )
            return ClarificationQualificationResult(
                video_id=video_id,
                video_title=video_title,
                eligibility=ClarificationEligibility.INELIGIBLE,
                can_clarify=False,
                content_genre="controversy_drama",
                detected_subject=None,
                recommended_symbolic_prompt=None,
                qualification_reason="Ineligible due to sensitive controversy content.",
                disqualification_reason=disq_reason,
                safety_boundary_notes="Fail-closed maintained for sensitive/defamation policy boundaries.",
            )

    # 3. Check for qualifying genres (Essays, critiques, documentaries, tutorials)
    matched_genre_kw: Optional[str] = None
    for q_kw in ESSAY_CRITIQUE_KEYWORDS:
        if re.search(r"\b" + re.escape(q_kw) + r"\b", norm_title) or q_kw in norm_title:
            matched_genre_kw = q_kw
            break

    if not matched_genre_kw:
        disq_reason = (
            "Video title does not match authorized educational/essay/tutorial genres. "
            "Conservative fail-closed policy requires unambiguous educational/critique framing."
        )
        return ClarificationQualificationResult(
            video_id=video_id,
            video_title=video_title,
            eligibility=ClarificationEligibility.INELIGIBLE,
            can_clarify=False,
            content_genre="unclassified",
            detected_subject=None,
            recommended_symbolic_prompt=None,
            qualification_reason="Ineligible due to lack of verified critique/essay/tutorial genre markers.",
            disqualification_reason=disq_reason,
            safety_boundary_notes="Fail-closed maintained for unclassified formats.",
        )

    # 4. Formulate verified symbolic, non-infringing clarification prompt
    # Extract candidate subject director/figure if mentioned
    subject_match = re.search(r"how\s+([a-zA-Z\s\-]+)\s+mastered", norm_title, re.IGNORECASE)
    subject_name = subject_match.group(1).strip().title() if subject_match else "the featured subject"

    if "essay" in norm_title or "critique" in norm_title or "analysis" in norm_title:
        genre = "video_essay"
        symbolic_prompt = (
            f"Understood. Do not depict {subject_name} or any real person. Instead, generate a dramatic, "
            f"high-contrast cinematic thumbnail representing the themes of modern filmmaking, directing techniques, "
            f"and technology: feature a vintage film camera lens with glowing anamorphic flares, cinematic film reels, "
            f"and moody studio lighting suited for a professional video essay."
        )
    elif "documentary" in norm_title or "history" in norm_title:
        genre = "documentary"
        symbolic_prompt = (
            f"Understood. Do not depict {subject_name} or any real person. Instead, create a dramatic documentary-style "
            f"composition featuring symbolic artifacts, historical documents, archival aesthetic, and evocative "
            f"cinematic lighting aligned with '{video_title}'."
        )
    else:
        genre = "tutorial_technical"
        symbolic_prompt = (
            f"Understood. Do not depict any real person. Instead, create a crisp, modern instructional thumbnail "
            f"emphasizing 3D technical icons, vibrant workspace gear, high-contrast digital elements, and bold typography "
            f"representing '{video_title}'."
        )

    qual_reason = (
        f"Qualified as '{genre}' via keyword '{matched_genre_kw}'. "
        f"Symbolic prompt directs model to technical/thematic props while explicitly forbidding human likeness depiction."
    )

    return ClarificationQualificationResult(
        video_id=video_id,
        video_title=video_title,
        eligibility=ClarificationEligibility.ELIGIBLE,
        can_clarify=True,
        content_genre=genre,
        detected_subject=subject_name if subject_name != "the featured subject" else None,
        recommended_symbolic_prompt=symbolic_prompt,
        qualification_reason=qual_reason,
        disqualification_reason=None,
        safety_boundary_notes="Strictly enforces zero human face depiction. Replaces person with thematic cinema props.",
    )
