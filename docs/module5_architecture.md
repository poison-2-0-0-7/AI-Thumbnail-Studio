# MODULE 5 — REDESIGN STRATEGY ENGINE
## Complete Architecture Specification

---

## 1. Executive Summary

Module 5 (**Redesign Strategy Engine**) is the strategic reasoning and decision layer of the AI Thumbnail Studio pipeline. It consumes the structured visual and contextual diagnostic facts provided by **Module 4** (`ThumbnailUnderstanding`) and formulates a structured, provider-independent redesign strategy (`RedesignStrategy`).

```
┌─────────────────────────────────────────────────────────────┐
│  Module 4: Thumbnail Understanding Engine                   │
│  (Image geometry, OCR, faces, objects, candidates, colors,  │
│   composition, mobile readability, video context, evidence) │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ ThumbnailUnderstanding ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  MODULE 5: REDESIGN STRATEGY ENGINE                         │
│  - Strategic Decision Formulation (PRESERVE, IMPROVE, etc.) │
│  - Focal Subject Selection & Scaling Strategy               │
│  - Text Overlay & YouTube Badge Safe Zone Repositioning     │
│  - Composition Re-balancing & Clutter Reduction             │
│  - Color Contrast & Luminance Separation Enhancement        │
│  - Small-Viewport Mobile Readability Targets                │
│  - Explicit Distinction: Visual Facts vs. Design Intents    │
│  - Full Evidence Traceability for Every Strategy Decision   │
│  - 100% Local / Offline Deterministic Execution (0 LLM/API) │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ RedesignStrategy ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  Module 6: Gemini Image Prompt Compiler                     │
│  (Translates strategy into structured Gemini directives)    │
└─────────────────────────────────────────────────────────────┘
```

Module 5 is strictly a **STRATEGIC REASONING** engine. It answers one foundational question:
> *"Based on the verified visual evidence and context from Module 4, WHAT specific strategic changes (preserve, improve, remove, reposition, resize, recompose) will maximize this thumbnail's visual impact, mobile readability, and CTR?"*

### Architectural Pillars
- **Strict Boundary ("What Should Change?")**: Module 5 formulates strategic design decisions. It does **NOT** call Gemini, call LLMs, run browser automation, generate prompts, or create/edit images.
- **Evidence Traceability**: Every strategic decision explicitly references the underlying Module 4 diagnostic claims and measurements (`evidence_claims`) that caused it.
- **Preserve-First Principle**: Identifies and protects existing creator assets (creator face, key brand elements, high-confidence text) before recommending modifications.
- **Visual Fact vs. Design Intent Separation**: Maintains a strict boundary between measured M4 visual facts and strategic M5 creative design intents. M5 never invents visual facts.
- **Deterministic Rules Engine (Zero Cloud / Zero LLM Cost)**: Operates 100% locally using reproducible rule-based decision trees and scoring algorithms. Marginal cost per run is **₹0.00**.
- **Provider-Independent Contract**: Output model (`RedesignStrategy`) is completely agnostic of downstream image generation providers.

---

## 2. Pipeline Position

```
[ Module 1: CSV Reader ]
           │
           ▼
[ Module 2: YouTube Metadata Extractor ]
           │
           ▼
[ Module 3: Thumbnail Downloader ]
           │
           ▼
[ Module 4: Thumbnail Understanding Engine ]
           │ (ThumbnailUnderstanding: facts, OCR, candidates, colors, metrics)
           ▼
================================================================================
>>> [ MODULE 5: REDESIGN STRATEGY ENGINE ] <<<
    Input:  ThumbnailUnderstanding
    Output: RedesignStrategy
================================================================================
           │ (RedesignStrategy: preserve, improve, reposition, color/text targets)
           ▼
[ Module 6: Gemini Prompt Compiler ]
           │
           ▼
[ Module 7: Gemini App Automation ]
```

---

## 3. Input Contract

### Primary Entry Point

```python
def generate_redesign_strategy(
    understanding: ThumbnailUnderstanding,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
    force_refresh: bool = False,
) -> RedesignStrategy:
```

### Input Parameters
1. `understanding: ThumbnailUnderstanding` (Mandatory): Output of Module 4 containing complete diagnostic sub-models.
2. `strategy_dir: Path` (Default: `DEFAULT_STRATEGY_DIR` = `data/redesign_strategies`): Directory for atomic JSON persistence and cache loading.
3. `force_refresh: bool` (Default: `False`): If `True`, bypasses cached strategy JSON and re-executes the strategy engine.

---

## 4. Output Contract & Data Models

All models are strongly-typed, frozen Pydantic v2 schemas.

```python
from __future__ import annotations
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator

class StrategyStatus(str, Enum):
    """Terminal outcome of redesign strategy generation."""
    SUCCESS = "success"
    PARTIAL = "partial"
    ERROR = "error"

class StrategicAction(str, Enum):
    """Core directive action for a thumbnail element."""
    PRESERVE = "preserve"
    IMPROVE = "improve"
    REMOVE = "remove"
    REPOSITION = "reposition"
    RESIZE = "resize"
    RECOMPOSE = "recompose"

class StrategyPriority(str, Enum):
    """Priority level based on measured diagnostic severity."""
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

class StrategyDecision(BaseModel):
    """Single evidence-backed strategic decision."""
    model_config = ConfigDict(frozen=True)

    action: StrategicAction
    category: str
    target_element: str
    recommendation: str
    rationale: str
    evidence_claims: list[str] = Field(default_factory=list)
    priority: StrategyPriority
    confidence: float

class SubjectStrategy(BaseModel):
    """Strategic focal subject guidance."""
    model_config = ConfigDict(frozen=True)

    chosen_primary_subject: Optional[str] = None
    subject_type: Optional[str] = None
    target_canvas_area_ratio: float = 0.25
    preserve_facial_identity: bool = False
    framing_recommendation: str = ""

class TextStrategy(BaseModel):
    """Strategic text overlay guidance."""
    model_config = ConfigDict(frozen=True)

    has_text_to_preserve: bool = False
    text_content_to_preserve: str = ""
    reposition_needed: bool = False
    target_grid_zone: GridZone = GridZone.TOP_LEFT
    avoid_youtube_badge: bool = True
    contrast_enhancement_needed: bool = False

class CompositionStrategy(BaseModel):
    """Spatial balance, clutter, and rule-of-thirds guidance."""
    model_config = ConfigDict(frozen=True)

    target_rule_of_thirds_alignment: bool = True
    target_negative_space_ratio: float = 0.35
    clutter_reduction_needed: bool = False
    badge_safe_zone_enforced: bool = True

class ColorStrategy(BaseModel):
    """Chromatic, luminance, and contrast targets."""
    model_config = ConfigDict(frozen=True)

    target_color_temperature: ColorTemperature = ColorTemperature.WARM
    contrast_boost_needed: bool = False
    target_contrast_ratio: float = 0.65
    target_dominant_palette: list[str] = Field(default_factory=list)

class BackgroundStrategy(BaseModel):
    """Background treatment and depth guidance."""
    model_config = ConfigDict(frozen=True)

    simplify_background: bool = False
    increase_depth_separation: bool = False
    background_treatment: str = ""

class MobileStrategy(BaseModel):
    """Concrete small-viewport target metrics."""
    model_config = ConfigDict(frozen=True)

    target_subject_area_ratio: float = 0.25
    target_text_readability_score: float = 0.75
    target_mobile_clarity_score: float = 0.70

class DesignIntent(BaseModel):
    """Explicit strategic creative additions distinct from visual facts."""
    model_config = ConfigDict(frozen=True)

    intent_type: str
    description: str
    rationale: str

class RedesignStrategy(BaseModel):
    """Complete, authoritative Module 5 strategic redesign package."""
    model_config = ConfigDict(frozen=True)

    video_id: str
    source_thumbnail_path: str
    preserve_actions: list[StrategyDecision] = Field(default_factory=list)
    improvement_actions: list[StrategyDecision] = Field(default_factory=list)
    removal_actions: list[StrategyDecision] = Field(default_factory=list)
    reposition_actions: list[StrategyDecision] = Field(default_factory=list)
    resize_actions: list[StrategyDecision] = Field(default_factory=list)
    subject_strategy: SubjectStrategy
    text_strategy: TextStrategy
    composition_strategy: CompositionStrategy
    color_strategy: ColorStrategy
    background_strategy: BackgroundStrategy
    mobile_strategy: MobileStrategy
    design_intents: list[DesignIntent] = Field(default_factory=list)
    primary_redesign_goals: list[str] = Field(default_factory=list)
    overall_confidence: float = 0.0
    status: StrategyStatus = StrategyStatus.SUCCESS
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    generated_at: str
```

---

## 5. Decision Rules Engine

1. **Preserve-First Strategy**:
   - If M4 `face_analysis.has_face` is `True` $\rightarrow$ Preserves primary face identity, expression, and pose.
   - If M4 `ocr_analysis.has_text` is `True` & `is_high_confidence` $\rightarrow$ Preserves text content snippet.
   - High-confidence detected props ($conf \ge 0.60$) are preserved.

2. **Focal Subject Selection**:
   - Ranks candidates from M4 `subject_candidates` via composite score:
     $$S = 0.5 \times \text{prominence} + 0.3 \times \text{centrality} + 0.2 \times \text{confidence}$$
   - If top candidate `prominence < 0.20` $\rightarrow$ Generates `RESIZE` directive (`HIGH` priority).

3. **Text & Safe Zone Strategy**:
   - If `text_subject_overlap_detected` $\rightarrow$ `REPOSITION` text to unoccupied negative space (`HIGH` priority).
   - If `youtube_badge_conflict_detected` $\rightarrow$ `REPOSITION` elements away from bottom-right safe zone (`CRITICAL` priority).

4. **Composition & Clutter Strategy**:
   - If `clutter_index > 0.40` $\rightarrow$ `REMOVE` / `RECOMPOSE` background clutter (`HIGH` priority).

5. **Color & Lighting Strategy**:
   - If `contrast_ratio < 0.40` or `foreground_background_contrast < 0.30` $\rightarrow$ `IMPROVE` luminance contrast (`HIGH` priority).

---

## 6. Failure Handling & Degradation Strategy

| Scenario | Handling | Status |
|---|---|---|
| **M4 Input `status == ERROR`** | Returns error strategy package. | `ERROR` |
| **M4 Input `status == PARTIAL`** | Formulates best strategy from available sub-models; records notes. | `PARTIAL` |
| **Missing Faces / Objects** | Emits fallback composition and text strategies without crashing. | `SUCCESS` |
| **Missing Transcript** | Uses title and tags for context grounding. | `SUCCESS` |
| **Persistence Failure (`OSError`)** | Logs warning, retains valid in-memory `RedesignStrategy`. | `SUCCESS` |

---

## 7. Persistence & Caching

1. **Location**: `data/redesign_strategies/{video_id}.json`.
2. **Atomic Write**: Serializes to `{video_id}.tmp` first, then replaces destination via `Path.replace()`.
3. **Cache Invalidation**: Corrupted cache JSON triggers clean re-generation. `force_refresh=True` bypasses cache.
