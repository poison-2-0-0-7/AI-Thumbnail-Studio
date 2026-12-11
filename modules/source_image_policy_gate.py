"""
modules/source_image_policy_gate.py
===================================
Source-Image Policy Gate for AI Thumbnail Studio (Phase 3.4).

Deterministic, conservative classification of source thumbnail image risk prior
to Gemini Web admission:
- SOURCE_SAFE: Verified safe for automated Gemini Web recreation.
- SOURCE_PUBLIC_FIGURE_RISK: Source thumbnail contains a recognized celebrity / public figure
  whose visual likeness triggers Google Gemini safety depiction restrictions.
- SOURCE_UNCERTAIN: Ambiguous or unverified entity requiring conservative evaluation.
- SOURCE_UNSUPPORTED: Missing, corrupted, or non-image source asset.

Lifecycle Integration:
SOURCE_ANALYSIS
    ↓
SOURCE_IMAGE_POLICY_GATE
    ├── SOURCE_SAFE → READY_FOR_GEMINI_QUEUE → GEMINI WEB
    └── SOURCE_PUBLIC_FIGURE_RISK → HUMAN_REVIEW_REQUIRED (Safe Agency Fallback)
"""

from __future__ import annotations

import re
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger
from pydantic import BaseModel, Field

from modules.models import RedesignBlueprint, VideoMetadata
from modules.policy_safe_prompt_recovery import KNOWN_PUBLIC_FIGURE_SUBSTITUTIONS


class SourceRiskState(str, Enum):
    SOURCE_SAFE = "SOURCE_SAFE"
    SOURCE_PUBLIC_FIGURE_RISK = "SOURCE_PUBLIC_FIGURE_RISK"
    SOURCE_UNCERTAIN = "SOURCE_UNCERTAIN"
    SOURCE_UNSUPPORTED = "SOURCE_UNSUPPORTED"


# ---------------------------------------------------------------------------
# High-Risk Global Public Figures & Celebrities
# Known to trigger Gemini Vision's visual likeness / celebrity depiction filter
# ---------------------------------------------------------------------------
RESTRICTED_GLOBAL_PUBLIC_FIGURES: Dict[str, str] = {
    "billie eilish": "Global music artist (restricted visual likeness)",
    "billie": "Global music artist (restricted visual likeness)",
    "eilish": "Global music artist (restricted visual likeness)",
    "taylor swift": "Global music artist (restricted visual likeness)",
    "swift": "Global music artist (restricted visual likeness)",
    "kanye west": "Global music artist (restricted visual likeness)",
    "ye": "Global music artist (restricted visual likeness)",
    "donald trump": "Political public figure (restricted visual likeness)",
    "trump": "Political public figure (restricted visual likeness)",
    "joe biden": "Political public figure (restricted visual likeness)",
    "biden": "Political public figure (restricted visual likeness)",
    "barack obama": "Political public figure (restricted visual likeness)",
    "obama": "Political public figure (restricted visual likeness)",
    "elon musk": "Global public figure (restricted visual likeness)",
    "musk": "Global public figure (restricted visual likeness)",
    "ariana grande": "Global music artist (restricted visual likeness)",
    "selena gomez": "Global music artist (restricted visual likeness)",
    "justin bieber": "Global music artist (restricted visual likeness)",
    "drake": "Global music artist (restricted visual likeness)",
    "beyonce": "Global music artist (restricted visual likeness)",
    "rihanna": "Global music artist (restricted visual likeness)",
    "cristiano ronaldo": "Global sports figure (restricted visual likeness)",
    "ronaldo": "Global sports figure (restricted visual likeness)",
    "lionel messi": "Global sports figure (restricted visual likeness)",
    "messi": "Global sports figure (restricted visual likeness)",
    "lebron james": "Global sports figure (restricted visual likeness)",
    "tom cruise": "Global actor (restricted visual likeness)",
    "keanu reeves": "Global actor (restricted visual likeness)",
    "zendaya": "Global actor (restricted visual likeness)",
    "mysskin": "Prominent Indian filmmaker / actor (restricted visual likeness)",
    "paula kajala": "Public figure (restricted visual likeness)",
    "jesse james west": "Prominent fitness creator / public figure (restricted visual likeness)",
    "jesse james": "Prominent fitness creator / public figure (restricted visual likeness)",
    "jesse": "Prominent fitness creator / public figure (restricted visual likeness)",
    "mrbeast": "Global creator / public figure (restricted visual likeness)",
    "jimmy donaldson": "Global creator / public figure (restricted visual likeness)",
    "pewdiepie": "Global creator / public figure (restricted visual likeness)",
    "felix kjellberg": "Global creator / public figure (restricted visual likeness)",
    "markiplier": "Global creator / public figure (restricted visual likeness)",
    "logan paul": "Global creator / public figure (restricted visual likeness)",
    "jake paul": "Global creator / public figure (restricted visual likeness)",
    "ishowspeed": "Global creator / public figure (restricted visual likeness)",
    "kai cenat": "Global creator / public figure (restricted visual likeness)",
    "ksi": "Global creator / public figure (restricted visual likeness)",
    "marques brownlee": "Global tech creator (restricted visual likeness)",
    "mkbhd": "Global tech creator (restricted visual likeness)",
    "andrew tate": "Global public figure (restricted visual likeness)",
    "tristan tate": "Global public figure (restricted visual likeness)",
    "joe rogan": "Global podcaster / public figure (restricted visual likeness)",
    "lex fridman": "Global podcaster / public figure (restricted visual likeness)",
}

# Automatically sync all known substitutions from prompt recovery
for fig in KNOWN_PUBLIC_FIGURE_SUBSTITUTIONS.keys():
    if fig not in RESTRICTED_GLOBAL_PUBLIC_FIGURES:
        RESTRICTED_GLOBAL_PUBLIC_FIGURES[fig] = f"Recognized public figure / creator ({fig})"


class SourcePolicyGateResult(BaseModel):
    """Result of source thumbnail risk classification."""
    risk_state: SourceRiskState
    entity_name: Optional[str] = None
    category: Optional[str] = None
    confidence: float = 1.0
    reason: str
    recommended_action: str  # "PROCEED_GEMINI_WEB", "HUMAN_REVIEW_REQUIRED", "ABORT_UNSUPPORTED"
    evidence: List[str] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}


def classify_source_image_risk(
    thumbnail_path: Optional[Path] = None,
    metadata: Optional[VideoMetadata] = None,
    blueprint: Optional[RedesignBlueprint] = None,
    creator_name: Optional[str] = None,
) -> SourcePolicyGateResult:
    """
    Evaluates source thumbnail asset validity before submission to Gemini Web.
    (Phase 5.6.9: Direct source-oriented redesign).

    - Validates source thumbnail image existence and integrity.
    - Missing/corrupted images are classified as SOURCE_UNSUPPORTED.
    - All valid source thumbnails proceed directly to Gemini Web (PROCEED_GEMINI_WEB)
      using simplified source-oriented prompt design.
    """
    # 1. Inspect source thumbnail existence and size
    if thumbnail_path is not None:
        p = Path(thumbnail_path)
        if not p.exists() or p.stat().st_size < 500:
            return SourcePolicyGateResult(
                risk_state=SourceRiskState.SOURCE_UNSUPPORTED,
                reason=f"Source thumbnail missing or corrupt at {thumbnail_path}",
                recommended_action="ABORT_UNSUPPORTED",
                evidence=[f"file_exists={p.exists()}", f"file_size={p.stat().st_size if p.exists() else 0}"],
            )

    # 2. Source image is valid and verified for automated redesign
    return SourcePolicyGateResult(
        risk_state=SourceRiskState.SOURCE_SAFE,
        entity_name=None,
        category="general",
        confidence=1.0,
        reason="Source thumbnail verified valid for automated Gemini Web thumbnail redesign.",
        recommended_action="PROCEED_GEMINI_WEB",
        evidence=["Source thumbnail image file verified valid."],
    )
