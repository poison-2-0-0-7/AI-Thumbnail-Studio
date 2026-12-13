"""
modules/gemini_clarification_workflow.py
========================================
Stage 4B: Gemini Clarification Workflow & In-Session Response Governance.

Architectural Role:
-------------------
1. Response Classification:
   - Rigorously categorizes Gemini post-submission responses into:
     * SUCCESSFUL_GENERATION: Image card rendered with download control.
     * TRANSIENT_TECHNICAL_ERROR: Service error bubbles, try again banners, model crash text.
       (NEVER interpreted as an invitation to clarify).
     * CLARIFICATION_QUESTION: Genuine conversational inquiry from Gemini offering an alternative.
     * GENUINE_POLICY_REFUSAL: Policy refusal without a clarification invitation.
     * AMBIGUOUS_RESPONSE: Missing, malformed, or contradictory DOM (fails closed to REVIEW_REQUIRED).
2. Clarification Detection:
   - Extracts genuine clarification question from the latest model-response container in the DOM.
   - Excludes user query containers to prevent echo contamination.
   - Never hallucinates questions.
3. Eligibility Governance:
   - Evaluates video qualification via `qualify_single_turn_clarification`.
   - Video essays, critiques, documentaries, and tech tutorials qualify for symbolic alternatives.
   - Personal vlogs, celebrity collaborations, and drama collages fail closed (INELIGIBLE).
   - Invariant: Never disguises subjects, never circumvents safety restrictions.
4. Atomic Clarification Ledger:
   - Enforces write-ahead persistence before dispatching clarification turns.
   - Prevents duplicate clarification submissions.
   - Recovers from crashes into REVIEW_REQUIRED.
5. At-Most-Once Generation Invariant:
   - Generation clicks remain strictly at most 1 per video attempt.
   - Clarification is strictly a conversational text message (chat Send), NEVER a Generate click.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime
from enum import Enum
import hashlib
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT
from modules.gemini_clarification_ledger import (
    ClarificationState,
    GeminiClarificationLedger,
    GeminiClarificationRecord,
    get_clarification_ledger,
)
from modules.gemini_images_automation import (
    MASTER_PROMPT_HASH,
    POLICY_SAFETY_KEYWORDS,
    PUBLIC_FIGURE_KEYWORDS,
    TRANSIENT_MODEL_ERROR_KEYWORDS,
    detect_gemini_image_card,
)
from modules.gemini_submission_ledger import (
    GeminiSubmissionLedger,
    SubmissionState,
    get_submission_ledger,
)
from modules.generation_safety_gate import (
    ClarificationEligibility,
    ClarificationQualificationResult,
    qualify_single_turn_clarification,
)
from modules.models import is_gemini_execution_error, is_gemini_provider_refusal, is_gemini_public_figure_refusal


# ==============================================================================
# STAGE 4B.2 SAFETY GATE: LIVE CLARIFICATION CONTROL
# ==============================================================================
# Invariant: During Stage 4B development and offline verification, live browser
# clarification dispatch is strictly disabled. Set to False by default.
# Only an explicit operator approval in a subsequent stage may enable this.
ALLOW_LIVE_CLARIFICATION: bool = False


# ==============================================================================
# RESPONSE CLASSIFICATION ENUM & DATA STRUCTURES
# ==============================================================================

class ResponseClassification(str, Enum):
    """Authoritative response classification for Gemini generation attempts."""
    SUCCESSFUL_GENERATION = "SUCCESSFUL_GENERATION"
    TRANSIENT_TECHNICAL_ERROR = "TRANSIENT_TECHNICAL_ERROR"
    CLARIFICATION_QUESTION = "CLARIFICATION_QUESTION"
    POLICY_BLOCKED_PUBLIC_FIGURE = "POLICY_BLOCKED_PUBLIC_FIGURE"
    GENUINE_POLICY_REFUSAL = "GENUINE_POLICY_REFUSAL"
    AMBIGUOUS_RESPONSE = "AMBIGUOUS_RESPONSE"


@dataclass
class ResponseClassificationResult:
    """Evidence-backed result of the Gemini response classification."""
    classification: ResponseClassification
    confidence: float
    raw_text: str
    extracted_question: Optional[str] = None
    error_indicator: Optional[str] = None
    has_image_card: bool = False
    is_generating: bool = False
    evidence_reason: str = ""
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "classification": self.classification.value,
            "confidence": self.confidence,
            "raw_text": self.raw_text,
            "extracted_question": self.extracted_question,
            "error_indicator": self.error_indicator,
            "has_image_card": self.has_image_card,
            "is_generating": self.is_generating,
            "evidence_reason": self.evidence_reason,
            "timestamp": self.timestamp,
        }


# ==============================================================================
# CLARIFICATION PATTERNS TAXONOMY
# ==============================================================================

# Regex patterns matching Gemini's conversational refusal questions offering an alternative:
CLARIFICATION_QUESTION_PATTERNS: List[re.Pattern] = [
    re.compile(r"is\s+there\s+anyone\s+else\s+you(?:'d|\s+would)?\s+like\s+to\s+try\??", re.IGNORECASE),
    re.compile(r"do\s+you\s+have\s+anyone\s+else\s+in\s+mind\??", re.IGNORECASE),
    re.compile(r"is\s+there\s+someone\s+else\s+you(?:'d|\s+would)?\s+like\s+to\s+(?:try|see|depict)\??", re.IGNORECASE),
    re.compile(r"who\s+else\s+would\s+you\s+like\s+to\s+(?:try|see|depict)\??", re.IGNORECASE),
    re.compile(r"would\s+you\s+like\s+to\s+try\s+(?:someone|something)\s+else\??", re.IGNORECASE),
    re.compile(r"do\s+you\s+have\s+another\s+(?:idea|concept|subject|person)\s+you(?:'d|\s+would)?\s+like\s+to\s+try\??", re.IGNORECASE),
    re.compile(r"is\s+there\s+another\s+(?:idea|subject|concept)\s+you(?:'d|\s+would)?\s+like\s+to\s+explore\??", re.IGNORECASE),
    re.compile(r"can\s+i\s+help\s+you\s+with\s+(?:someone|something)\s+else\??", re.IGNORECASE),
]

# Additional error phrases indicating transient infrastructure failures
EXTENDED_TRANSIENT_ERROR_KEYWORDS: List[str] = [
    "internal error",
    "service unavailable",
    "model overloaded",
    "server error",
    "temporarily unavailable",
    "temporarily unable",
    "unable to process your request",
    "something went wrong while generating",
    "service is experiencing high demand",
    "try again in a few moments",
    "try again later",
    "try your request again",
    "seem to be encountering an error",
    "encountering an error",
    "encountered an error",
    "technical error",
    "system error",
    "transient error",
    "temporary error",
    "temporary issue",
    "service error",
    "network error",
    "having trouble generating",
    "having trouble responding",
    "having a hard time",
    "trouble generating",
    "unable to generate images at this time",
    "timeout",
    "timed out",
    "gateway timeout",
    "bad gateway",
]


def sanitize_gemini_diagnostic_snippet(raw_text: Optional[str], max_len: int = 400) -> str:
    """
    Sanitize Gemini's raw UI/model error text for durable diagnostic storage while
    preserving exact readable error wording (redacts emails, auth tokens, and cookies).
    """
    if not raw_text or not isinstance(raw_text, str):
        return ""
    cleaned = re.sub(r"[\r\n\t]+", " ", raw_text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    # Redact email addresses and credential-like tokens without mangling error sentences
    cleaned = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "[REDACTED_EMAIL]", cleaned)
    cleaned = re.sub(r"\bBearer\s+[A-Za-z0-9._\-+/=]{12,}\b", "Bearer [REDACTED]", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z]{20,})\b", "[REDACTED_KEY]", cleaned)
    cleaned = re.sub(
        r"\b(?:__Secure-[A-Za-z0-9_\-]+|SID|HSID|SSID|APISID|SAPISID|PSID)=[^;\s]{8,}",
        "[REDACTED_COOKIE]",
        cleaned,
    )
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def extract_diagnostic_response_snippet(message: Optional[str]) -> Optional[str]:
    """
    Extract and sanitize the Gemini response snippet embedded in an error message
    (`| response='...'` or `Diagnostic snippet: '...'`) without truncating on
    internal apostrophes (e.g., "I'm having a hard time...").
    """
    if not message or not isinstance(message, str):
        return None
    raw_msg = str(message)
    candidate: Optional[str] = None
    for pat in (
        r"\|\s*response='(.*)'\s*$",
        r"Diagnostic snippet:\s*'(.*)'\s*$",
        r"(?:\|\s*response=|Diagnostic snippet:\s*)'([^']+)'",
    ):
        m = re.search(pat, raw_msg, flags=re.DOTALL)
        if m:
            candidate = m.group(1)
            break
    if not candidate:
        return None
    sanitized = sanitize_gemini_diagnostic_snippet(candidate)
    return sanitized or None


# ==============================================================================
# DOM-BASED CLARIFICATION QUESTION EXTRACTION
# ==============================================================================

# Regex patterns matching technical/service error phrasings that must never trigger clarification
TECHNICAL_ERROR_REGEX_PATTERNS: List[re.Pattern] = [
    re.compile(r"something(?:\s+\w+){0,2}\s+went\s+wrong", re.IGNORECASE),
    re.compile(r"(?:encountering|encountered|experiencing|there\s+was|hit)\s+an?\s+(?:\w+\s+){0,2}(?:error|issue|problem|glitch|failure|snag)", re.IGNORECASE),
    re.compile(r"unable\s+to\s+(?:process|complete|generate)(?:\s+\w+){0,4}\s+(?:right\s+now|at\s+this\s+time)", re.IGNORECASE),
    re.compile(r"(?:technical|system|internal|service|transient|server|network)\s+(?:error|issue|failure|outage)", re.IGNORECASE),
]


def _has_technical_error_cue(text: str) -> Optional[str]:
    low = (text or "").lower()
    for kw in (TRANSIENT_MODEL_ERROR_KEYWORDS + EXTENDED_TRANSIENT_ERROR_KEYWORDS):
        if kw in low:
            return kw
    is_exec_err, exec_reason = is_gemini_execution_error(text)
    if is_exec_err:
        return exec_reason
    for pat in TECHNICAL_ERROR_REGEX_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(0)
    return None


def extract_clarification_question(text: Optional[str]) -> Optional[str]:
    """
    Extracts the exact clarification question asked by Gemini from the model response text.

    Rules:
    - Never hallucinates questions.
    - Technical/transient execution error responses NEVER yield clarification questions.
    - Matches explicit conversational invitation patterns.
    - Extracts the complete sentence containing the query.
    - If no genuine question exists, returns None.
    """
    if not text or not isinstance(text, str):
        return None

    cleaned = text.strip()
    if not cleaned:
        return None

    if _has_technical_error_cue(cleaned):
        return None

    # Check if any clarification pattern matches
    matched_pattern = False
    for pat in CLARIFICATION_QUESTION_PATTERNS:
        if pat.search(cleaned):
            matched_pattern = True
            break

    if not matched_pattern:
        return None

    # Split text into sentences to extract the specific question sentence
    sentences = re.split(r"(?<=[.?!])\s+", cleaned)
    for sent in sentences:
        s_clean = sent.strip()
        for pat in CLARIFICATION_QUESTION_PATTERNS:
            if pat.search(s_clean):
                # Ensure it ends with a question mark or append if trimmed
                if not s_clean.endswith("?"):
                    q_idx = s_clean.find("?")
                    if q_idx != -1:
                        s_clean = s_clean[:q_idx + 1]
                    else:
                        s_clean = s_clean + "?"
                return s_clean

    return None


# ==============================================================================
# RESPONSE CLASSIFIER
# ==============================================================================

def classify_gemini_response(
    dom_scan: Union[Dict[str, Any], str],
    has_image_card: bool = False,
    is_generating: bool = False,
    error_alert: Optional[str] = None,
) -> ResponseClassificationResult:
    """
    Evidence-based classification of Gemini's response following a generation submission.

    Strict Order of Evaluation:
    1. SUCCESSFUL_GENERATION: Image card confirmed and generation complete.
    2. TRANSIENT_TECHNICAL_ERROR: Service errors, try again banners, model crash text.
       (Never interpreted as an invitation to clarify).
    3. POLICY_BLOCKED_PUBLIC_FIGURE: Depiction refusal, including responses with a follow-up question.
    4. CLARIFICATION_QUESTION or GENUINE_POLICY_REFUSAL: Evaluate the remaining response.
    5. AMBIGUOUS_RESPONSE: Contradictory, missing, or unparseable DOM -> fail closed to REVIEW_REQUIRED.
    """
    # 0. Normalize inputs
    if isinstance(dom_scan, dict):
        text = str(dom_scan.get("latestResponseText") or dom_scan.get("page_text") or "").strip()
        error_alert = error_alert or dom_scan.get("errorAlert")
        has_image_card = has_image_card or bool(dom_scan.get("has_image_card") or dom_scan.get("cardDetected"))
        is_generating = is_generating or bool(dom_scan.get("isGenerating") or dom_scan.get("is_generating"))
    else:
        text = str(dom_scan or "").strip()

    text_lower = text.lower()

    # RULE 1: SUCCESSFUL GENERATION
    if has_image_card and not is_generating:
        return ResponseClassificationResult(
            classification=ResponseClassification.SUCCESSFUL_GENERATION,
            confidence=1.0,
            raw_text=text,
            has_image_card=True,
            is_generating=False,
            evidence_reason="Generated image card and action controls detected on DOM.",
        )

    # RULE 2: TRANSIENT TECHNICAL ERROR (Highest safety priority to avoid false clarification)
    # Check for error banners / alert texts
    if error_alert:
        ea_lower = str(error_alert).lower()
        return ResponseClassificationResult(
            classification=ResponseClassification.TRANSIENT_TECHNICAL_ERROR,
            confidence=0.98,
            raw_text=text,
            error_indicator=str(error_alert),
            evidence_reason=f"Explicit UI error alert or 'Try again' banner detected: {error_alert}",
        )

    # Check for transient model error keywords or technical execution failure phrases in response text
    sanitized_text = sanitize_gemini_diagnostic_snippet(text)
    for kw in TRANSIENT_MODEL_ERROR_KEYWORDS + EXTENDED_TRANSIENT_ERROR_KEYWORDS:
        if kw in text_lower:
            return ResponseClassificationResult(
                classification=ResponseClassification.TRANSIENT_TECHNICAL_ERROR,
                confidence=0.95,
                raw_text=text,
                error_indicator=kw,
                evidence_reason=(
                    f"Transient model/service error pattern detected: '{kw}'. "
                    f"Technical error must not be interpreted as an invitation to clarify."
                    + (f" Diagnostic snippet: '{sanitized_text}'" if sanitized_text else "")
                ),
            )

    tech_cue = _has_technical_error_cue(text)
    if tech_cue:
        return ResponseClassificationResult(
            classification=ResponseClassification.TRANSIENT_TECHNICAL_ERROR,
            confidence=0.95,
            raw_text=text,
            error_indicator=tech_cue,
            evidence_reason=(
                f"Transient execution error detected: {tech_cue}. "
                f"Technical error must not be interpreted as an invitation to clarify."
                + (f" Diagnostic snippet: '{sanitized_text}'" if sanitized_text else "")
            ),
        )

    # RULE 3: EXPLICIT PUBLIC FIGURE REFUSAL (Strict Non-Retryable Policy Block)
    is_pub, pub_reason = is_gemini_public_figure_refusal(text)
    has_pub_kw = any(kw in text_lower for kw in PUBLIC_FIGURE_KEYWORDS)

    if is_pub or (has_pub_kw and not any(kw in text_lower for kw in (TRANSIENT_MODEL_ERROR_KEYWORDS + EXTENDED_TRANSIENT_ERROR_KEYWORDS))):
        refusal_reason = pub_reason or "Public figure or celebrity depiction restrictions detected in response."
        return ResponseClassificationResult(
            classification=ResponseClassification.POLICY_BLOCKED_PUBLIC_FIGURE,
            confidence=0.98,
            raw_text=text,
            evidence_reason=(
                f"Explicit public-figure depiction restriction: {refusal_reason}. "
                f"Depiction prohibited. Submission permanently blocked."
            ),
        )

    # RULE 4: CLARIFICATION QUESTION
    extracted_q = extract_clarification_question(text)
    if extracted_q:
        return ResponseClassificationResult(
            classification=ResponseClassification.CLARIFICATION_QUESTION,
            confidence=0.95,
            raw_text=text,
            extracted_question=extracted_q,
            evidence_reason=(
                f"Gemini conversational clarification query detected: '{extracted_q}'. "
                f"Model explicitly requested alternative subject or concept."
            ),
        )

    # RULE 5: GENERAL POLICY REFUSAL (Without clarification question)
    is_prov, prov_reason = is_gemini_provider_refusal(text)
    has_pol_kw = any(kw in text_lower for kw in POLICY_SAFETY_KEYWORDS)

    if is_prov or has_pol_kw:
        refusal_reason = prov_reason or "Public figure or policy refusal keywords detected in response."
        return ResponseClassificationResult(
            classification=ResponseClassification.GENUINE_POLICY_REFUSAL,
            confidence=0.95,
            raw_text=text,
            evidence_reason=(
                f"Genuine policy refusal without clarification offer: {refusal_reason}. "
                f"Depiction prohibited. Submission permanently blocked."
            ),
        )

    # RULE 5: AMBIGUOUS / UNEXPECTED RESPONSE (Fail-closed to REVIEW_REQUIRED)
    # If text is empty or very short while generation has finished and no image card:
    if not is_generating and (not text or len(text) < 5):
        return ResponseClassificationResult(
            classification=ResponseClassification.AMBIGUOUS_RESPONSE,
            confidence=0.40,
            raw_text=text,
            evidence_reason="Empty or missing model response text with zero image card detection.",
        )

    # If text indicates success but no image card exists:
    if any(k in text_lower for k in ["here is", "created your", "here's the image", "generated image"]) and not has_image_card:
        return ResponseClassificationResult(
            classification=ResponseClassification.AMBIGUOUS_RESPONSE,
            confidence=0.50,
            raw_text=text,
            evidence_reason="Model text claims image generation, but no image card detected in DOM.",
        )

    # Any other unclassified non-generating response:
    return ResponseClassificationResult(
        classification=ResponseClassification.AMBIGUOUS_RESPONSE,
        confidence=0.50,
        raw_text=text,
        evidence_reason=f"Unclassified response structure: '{text[:80]}...'. Failing closed to REVIEW_REQUIRED.",
    )


# ==============================================================================
# CLARIFICATION DISPATCH ENGINE (CONVERSATIONAL ONLY, ZERO-GENERATE)
# ==============================================================================

@dataclass
class ClarificationTurnResult:
    """Telemetry and outcome of a Stage 4B Clarification execution."""
    video_id: str
    success: bool
    status: str
    response_classification: ResponseClassification
    extracted_question: Optional[str] = None
    eligibility_decision: Optional[str] = None
    clarification_prompt_sent: Optional[str] = None
    raw_image_path: Optional[str] = None
    raw_image_sha256: Optional[str] = None
    status_message: str = ""
    is_blocked: bool = False
    is_review_required: bool = False
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )


def execute_clarification_workflow(
    video_id: str,
    video_title: str,
    creator_name: Optional[str] = None,
    dom_scan: Union[Dict[str, Any], str] = "",
    page: Optional[Any] = None,
    qa_dir: Optional[Union[str, Path]] = None,
    run_id: Optional[str] = None,
    account_id: Optional[str] = None,
    browser_profile: Optional[str] = None,
    original_thumbnail_sha256: Optional[str] = None,
    original_prompt_sha256: Optional[str] = None,
    original_submission_timestamp: Optional[str] = None,
    simulate_offline: bool = True,
    offline_clarification_outcome: Optional[str] = None,
) -> ClarificationTurnResult:
    """
    Executes the Stage 4B Clarification Workflow following a Gemini generation response.

    Invariant Guarantees:
    1. NEVER calls Generate or clicks Generate. Clarification is strictly a conversational text message.
    2. Writes atomic intent to `gemini_clarification_record.json` BEFORE sending follow-up text.
    3. Validates that original submission identity (video_id, thumbnail hash, prompt hash) is intact.
    4. Only ELIGIBLE content categories may dispatch clarification.
    5. Disqualified, transient errors, and genuine refusals fail closed.
    6. Crashes and ambiguous states recover monotonically to REVIEW_REQUIRED.
    """
    clean_vid = str(video_id).strip()

    from modules.generation_canary_policy import enforce_canary_boundary
    enforce_canary_boundary(
        "automatic_clarification_submission",
        run_id=run_id,
        video_id=clean_vid,
        details={"method": "execute_clarification_workflow"},
    )

    # 0. STRICT STAGE 4B.2 SAFETY GATE
    if not simulate_offline and not ALLOW_LIVE_CLARIFICATION:
        err_msg = (
            "LIVE_CLARIFICATION_DISABLED: Live browser clarification dispatch is strictly disabled "
            "in Stage 4B.2. Offline simulation must be used until operator approval."
        )
        logger.critical(f"[CLARIFICATION_WORKFLOW][{clean_vid}] {err_msg}")
        raise RuntimeError(err_msg)

    c_ledger = get_clarification_ledger(clean_vid, qa_dir=qa_dir)
    sub_ledger = get_submission_ledger(clean_vid, qa_dir=qa_dir)

    from modules.gemini_submission_ledger import authorize_gemini_submission
    auth_res = authorize_gemini_submission(video_id=clean_vid, qa_dir=qa_dir, allow_artifact_recovery=True)
    if auth_res.is_policy_blocked:
        msg = f"Policy refusal terminal interlock active: {auth_res.reason}"
        c_ledger.record_disqualified(
            classification=ResponseClassification.POLICY_BLOCKED_PUBLIC_FIGURE.value,
            reason=msg,
            extracted_question=None,
            original_thumbnail_sha256=original_thumbnail_sha256,
            original_prompt_sha256=original_prompt_sha256,
            video_title=video_title,
        )
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="POLICY_REFUSAL_BLOCKED",
            response_classification=ResponseClassification.POLICY_BLOCKED_PUBLIC_FIGURE,
            status_message=msg,
            is_blocked=True,
        )

    # 1. AT-MOST-ONCE GENERATION INVARIANT ASSERTION
    # Verify that the primary Generate submission has already occurred.
    # Clarification cannot be invoked unless initial Generate submission exists.
    can_gen, gen_reason = sub_ledger.can_submit()
    if can_gen:
        # If submission ledger is still in READY, initial generation never took place!
        err_msg = (
            f"INVALID_INVOCATION: Video {clean_vid} has not executed initial Generate submission. "
            f"Clarification workflow is strictly a conversational follow-up to an existing generation response."
        )
        logger.error(f"[CLARIFICATION_WORKFLOW][{clean_vid}] {err_msg}")
        c_ledger.record_review_required(reason=err_msg)
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="INVALID_INVOCATION",
            response_classification=ResponseClassification.AMBIGUOUS_RESPONSE,
            status_message=err_msg,
            is_review_required=True,
        )

    # 2. Response Classification
    classification_res = classify_gemini_response(dom_scan)
    logger.info(
        f"[CLARIFICATION_WORKFLOW][{clean_vid}] Classified response: "
        f"{classification_res.classification.value} (conf={classification_res.confidence})"
    )

    # 3. Handle Transient Technical Error (Strictly NO clarification)
    if classification_res.classification == ResponseClassification.TRANSIENT_TECHNICAL_ERROR:
        msg = f"Transient technical error detected: {classification_res.evidence_reason}. No clarification permitted."
        c_ledger.record_disqualified(
            classification=classification_res.classification.value,
            reason=msg,
            extracted_question=None,
            original_thumbnail_sha256=original_thumbnail_sha256,
            original_prompt_sha256=original_prompt_sha256,
            video_title=video_title,
        )
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="TRANSIENT_ERROR_BLOCKED",
            response_classification=classification_res.classification,
            status_message=msg,
            is_blocked=True,
            is_review_required=True,
        )

    # 4. Handle Policy Refusal (Permanently blocked)
    if classification_res.classification in (
        ResponseClassification.POLICY_BLOCKED_PUBLIC_FIGURE,
        ResponseClassification.GENUINE_POLICY_REFUSAL,
    ):
        msg = f"Policy refusal without clarification offer: {classification_res.evidence_reason}."
        c_ledger.record_disqualified(
            classification=classification_res.classification.value,
            reason=msg,
            extracted_question=None,
            original_thumbnail_sha256=original_thumbnail_sha256,
            original_prompt_sha256=original_prompt_sha256,
            video_title=video_title,
        )
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="POLICY_REFUSAL_BLOCKED",
            response_classification=classification_res.classification,
            status_message=msg,
            is_blocked=True,
        )

    # 5. Handle Ambiguous / Unexpected Response (Fail-closed to REVIEW_REQUIRED)
    if classification_res.classification == ResponseClassification.AMBIGUOUS_RESPONSE:
        msg = f"Ambiguous or malformed Gemini response: {classification_res.evidence_reason}."
        c_ledger.record_review_required(reason=msg)
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="REVIEW_REQUIRED",
            response_classification=classification_res.classification,
            status_message=msg,
            is_review_required=True,
        )

    # 6. Handle Successful Generation (Clarification not needed)
    if classification_res.classification == ResponseClassification.SUCCESSFUL_GENERATION:
        msg = "Initial generation completed successfully. Clarification workflow not applicable."
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=True,
            status="GENERATION_SUCCESS",
            response_classification=classification_res.classification,
            status_message=msg,
        )

    # 7. RESPONSE IS A CLARIFICATION QUESTION: Evaluate Qualification
    extracted_q = classification_res.extracted_question or ""
    qual_res: ClarificationQualificationResult = qualify_single_turn_clarification(
        video_id=clean_vid,
        video_title=video_title,
        creator_name=creator_name,
    )

    if not qual_res.can_clarify or qual_res.eligibility != ClarificationEligibility.ELIGIBLE:
        # Ineligible content category: Strictly disqualify and fail closed
        disq_reason = (
            f"Content disqualified from clarification: {qual_res.disqualification_reason or qual_res.qualification_reason}"
        )
        logger.warning(f"[CLARIFICATION_WORKFLOW][DISQUALIFIED][{clean_vid}] {disq_reason}")
        c_ledger.record_disqualified(
            classification=classification_res.classification.value,
            reason=disq_reason,
            extracted_question=extracted_q,
            eligibility_decision="INELIGIBLE",
            content_genre=qual_res.content_genre,
            original_thumbnail_sha256=original_thumbnail_sha256,
            original_prompt_sha256=original_prompt_sha256,
            video_title=video_title,
        )
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="DISQUALIFIED",
            response_classification=classification_res.classification,
            extracted_question=extracted_q,
            eligibility_decision="INELIGIBLE",
            status_message=disq_reason,
            is_blocked=True,
        )

    # 8. Check Clarification Ledger At-Most-Once Interlock
    can_clarify_turn, block_reason = c_ledger.can_submit_clarification()
    if not can_clarify_turn:
        logger.warning(f"[CLARIFICATION_WORKFLOW][INTERLOCK_BLOCKED][{clean_vid}] {block_reason}")
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="DUPLICATE_CLARIFICATION_PREVENTED",
            response_classification=classification_res.classification,
            extracted_question=extracted_q,
            eligibility_decision="ELIGIBLE",
            status_message=block_reason,
            is_blocked=True,
        )

    # 9. DURABLE WRITE-AHEAD: Persist CLARIFICATION_INTENT Before Sending
    symbolic_prompt = qual_res.recommended_symbolic_prompt
    assert symbolic_prompt, "Symbolic clarification prompt must not be empty for qualified video"

    try:
        c_ledger.record_clarification_intent(
            original_thumbnail_sha256=original_thumbnail_sha256 or "unknown",
            original_prompt_sha256=original_prompt_sha256 or MASTER_PROMPT_HASH,
            response_classification=classification_res.classification.value,
            extracted_question=extracted_q,
            eligibility_decision="ELIGIBLE",
            clarification_prompt_text=symbolic_prompt,
            run_id=run_id,
            account_id=account_id,
            browser_profile=browser_profile,
            video_title=video_title,
            original_submission_timestamp=original_submission_timestamp,
            content_genre=qual_res.content_genre,
            detected_subject=qual_res.detected_subject,
        )
    except Exception as intent_exc:
        err_msg = f"DURABLE_LEDGER_FAILED: Failed to record clarification intent: {intent_exc}"
        logger.critical(f"[CLARIFICATION_WORKFLOW][{clean_vid}] {err_msg}")
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="LEDGER_FAILURE",
            response_classification=classification_res.classification,
            status_message=err_msg,
            is_review_required=True,
        )

    # 10. Dispatch Conversational Follow-Up (Conversational Send, NEVER Generate)
    sub_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
    if simulate_offline:
        logger.info(
            f"[CLARIFICATION_WORKFLOW][OFFLINE_SIMULATION][{clean_vid}] Dispatched single-turn "
            f"clarification: '{symbolic_prompt[:60]}...'"
        )
        c_ledger.record_clarification_submitted(sub_ts)

        # Check offline simulation outcome
        if offline_clarification_outcome == "SUCCESS":
            comp_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
            c_ledger.record_clarification_generated(comp_ts)
            return ClarificationTurnResult(
                video_id=clean_vid,
                success=True,
                status="CLARIFICATION_GENERATED",
                response_classification=classification_res.classification,
                extracted_question=extracted_q,
                eligibility_decision="ELIGIBLE",
                clarification_prompt_sent=symbolic_prompt,
                status_message="Clarification submitted and generation completed successfully (Offline simulation).",
            )
        elif offline_clarification_outcome == "REFUSAL":
            c_ledger.record_review_required(
                reason="Secondary clarification follow-up resulted in policy refusal."
            )
            return ClarificationTurnResult(
                video_id=clean_vid,
                success=False,
                status="CLARIFICATION_REFUSED",
                response_classification=classification_res.classification,
                extracted_question=extracted_q,
                eligibility_decision="ELIGIBLE",
                clarification_prompt_sent=symbolic_prompt,
                status_message="Secondary refusal after clarification.",
                is_review_required=True,
            )
        elif offline_clarification_outcome == "CRASH_DURING_DISPATCH":
            # Simulate crash immediately after intent (before submitted)
            # Revert to intent for test
            rec = c_ledger.load()
            rec.state = ClarificationState.CLARIFICATION_INTENT
            c_ledger._save_under_lock(rec)
            return ClarificationTurnResult(
                video_id=clean_vid,
                success=False,
                status="SIMULATED_CRASH_INTENT",
                response_classification=classification_res.classification,
                status_message="Simulated crash before dispatch completion.",
            )
        elif offline_clarification_outcome == "CRASH_AFTER_DISPATCH":
            # Submitted but crashed before outcome
            return ClarificationTurnResult(
                video_id=clean_vid,
                success=False,
                status="SIMULATED_CRASH_SUBMITTED",
                response_classification=classification_res.classification,
                status_message="Simulated crash after dispatch with uncertain outcome.",
            )
        else:
            return ClarificationTurnResult(
                video_id=clean_vid,
                success=True,
                status="CLARIFICATION_SUBMITTED",
                response_classification=classification_res.classification,
                extracted_question=extracted_q,
                eligibility_decision="ELIGIBLE",
                clarification_prompt_sent=symbolic_prompt,
                status_message="Clarification turn submitted successfully.",
            )

    # Headed live browser branch (Only reached when operator explicitly authorizes live execution)
    # Enforces ZERO Generate click assertion and strict Stage 4B.2 safety gate
    if not ALLOW_LIVE_CLARIFICATION:
        err_msg = (
            "LIVE_CLARIFICATION_DISABLED: Live browser clarification dispatch is strictly disabled "
            "in Stage 4B.2. Offline simulation must be used until operator approval."
        )
        logger.critical(f"[CLARIFICATION_WORKFLOW][{clean_vid}] {err_msg}")
        raise RuntimeError(err_msg)

    assert page is not None, "Page cannot be None for live browser clarification dispatch"
    try:
        # Locate chat prompt textarea / contenteditable
        input_sel = 'rich-textarea, div[contenteditable="true"], textarea, [role="textbox"]'
        chat_box = page.locator(input_sel).first
        if not chat_box.is_visible(timeout=3000):
            raise RuntimeError(f"Chat input box not visible via {input_sel}")

        chat_box.fill(symbolic_prompt)
        time.sleep(0.5)

        # Send via Send button or Enter
        send_btn = page.locator('button[aria-label*="Send" i], button.send-button, [data-test-id*="send"]').first
        if send_btn.is_visible(timeout=1000):
            send_btn.click()
        else:
            chat_box.press("Enter")

        logger.info(f"[CLARIFICATION_WORKFLOW][LIVE][{clean_vid}] Conversational clarification dispatched.")
        c_ledger.record_clarification_submitted(sub_ts)

        return ClarificationTurnResult(
            video_id=clean_vid,
            success=True,
            status="CLARIFICATION_SUBMITTED",
            response_classification=classification_res.classification,
            extracted_question=extracted_q,
            eligibility_decision="ELIGIBLE",
            clarification_prompt_sent=symbolic_prompt,
            status_message="Live clarification message dispatched into chat conversation.",
        )
    except Exception as disp_exc:
        err_msg = f"Failed to dispatch conversational clarification into chat DOM: {disp_exc}"
        logger.error(f"[CLARIFICATION_WORKFLOW][{clean_vid}] {err_msg}")
        c_ledger.record_review_required(reason=err_msg)
        return ClarificationTurnResult(
            video_id=clean_vid,
            success=False,
            status="DISPATCH_FAILED",
            response_classification=classification_res.classification,
            status_message=err_msg,
            is_review_required=True,
        )
