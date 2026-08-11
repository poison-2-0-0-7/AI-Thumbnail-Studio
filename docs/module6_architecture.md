# MODULE 6 — GEMINI PROMPT BUILDER
## Complete Architecture Specification

---

## 1. Executive Summary

Module 6 (**Gemini Prompt Builder**) is the deterministic prompt compilation layer of the AI Thumbnail Studio pipeline. It consumes the structured redesign strategy package produced by **Module 5** (`RedesignStrategy`) and optional verified contextual facts from **Module 4** (`ThumbnailUnderstanding`), compiling them into a structured, provider-ready Gemini prompt package (`GeminiPromptPackage`).

```
┌─────────────────────────────────────────────────────────────┐
│  Module 5: Redesign Strategy Engine                         │
│  (Strategic actions, subject, text, composition, color,     │
│   background, mobile readability, design intents, evidence) │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ RedesignStrategy ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  MODULE 6: GEMINI PROMPT BUILDER                            │
│  - Deterministic Prompt Assembly & Section Structuring      │
│  - Prompt Injection Neutralization (Sanitizing user data)   │
│  - Evidence-Traceable Directive Translation                  │
│  - Strict Preservation vs. Change Differentiation           │
│  - Focused Negative Constraints Generation                   │
│  - Output Verification & Validation Rules Engine            │
│  - 100% Local / Offline Deterministic Execution (0 LLM/API) │
└──────────────────────────────┬──────────────────────────────┘
                               │ [ GeminiPromptPackage ]
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  Module 7: Gemini App Automation                            │
│  (Executes image generation/editing via Gemini App UI)      │
└──────────────────────────────┘
```

Module 6 is strictly a **COMPILER**. It answers one foundational question:
> *"How do we translate Module 5's evidence-backed redesign strategy into a clear, structured, injection-safe natural-language instruction package for Gemini without thinking creatively, inventing facts, or making unrequested changes?"*

### Architectural Pillars
- **Strict Boundary ("How Do We Tell Gemini?")**: Module 6 is a pure compiler. It does **NOT** call Gemini APIs, call cloud LLMs, run browser automation, generate images, edit images, or rerun computer vision.
- **Pure Determinism**: 100% offline, reproducible string and data compilation algorithms. Given the same `RedesignStrategy` input, Module 6 outputs the exact same `GeminiPromptPackage`.
- **Prompt Injection Defense**: All user-controlled text strings (video title, channel name, transcript keywords, OCR text) are treated as untrusted DATA and sanitized before inclusion to prevent instruction override attacks.
- **Evidence Traceability Preservation**: Every major instruction block retains explicit references to the underlying M5 strategy decisions and M4 evidence claims that generated it.
- **Visual Fact vs. Design Intent Integrity**: Maintains strict separation between verified source facts and strategic creative additions (`DesignIntent`). Never converts transcript text into claims of visual presence.
- **Provider-Independent Contract**: Output model (`GeminiPromptPackage`) formats natural-language instructions suitable for Gemini App automation (Module 7) while remaining internally provider-agnostic.

---

## 2. Pipeline Position

```
[ Module 4: Thumbnail Understanding Engine ]
           │
           ▼
[ Module 5: Redesign Strategy Engine ]
           │ (RedesignStrategy)
           ▼
================================================================================
>>> [ MODULE 6: GEMINI PROMPT BUILDER ] <<<
    Input:  RedesignStrategy (+ optional ThumbnailUnderstanding)
    Output: GeminiPromptPackage
================================================================================
           │ (GeminiPromptPackage: compiled_prompt, system/task instructions, etc.)
           ▼
[ Module 7: Gemini App Automation ]
```

---

## 3. Input Contract

### Primary Entry Point

```python
def compile_gemini_prompt(
    strategy: RedesignStrategy,
    understanding: Optional[ThumbnailUnderstanding] = None,
    package_dir: Path = DEFAULT_PROMPT_PACKAGE_DIR,
    force_refresh: bool = False,
) -> GeminiPromptPackage:
```

### Input Parameters
1. `strategy: RedesignStrategy` (Mandatory): Output of Module 5 containing strategic actions, sub-strategies, and evidence claims.
2. `understanding: Optional[ThumbnailUnderstanding]` (Optional): Output of Module 4 used only to retrieve verified source thumbnail paths or raw contextual metadata when needed.
3. `package_dir: Path` (Default: `DEFAULT_PROMPT_PACKAGE_DIR` = `data/prompt_packages`): Directory for atomic JSON persistence and cache loading.
4. `force_refresh: bool` (Default: `False`): If `True`, bypasses cached JSON and re-executes compilation.

---

## 4. Output Contract & Data Models

All models are strongly-typed, frozen Pydantic v2 schemas.

```python
from __future__ import annotations
from enum import Enum
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator

class PromptCompilerStatus(str, Enum):
    """Terminal outcome of prompt compilation."""
    SUCCESS = "success"
    PARTIAL = "partial"
    ERROR = "error"

class GeminiPromptPackage(BaseModel):
    """
    Complete, authoritative Module 6 prompt compilation package.
    Consolidated output consumed by Module 7 (Gemini App Automation).
    """
    model_config = ConfigDict(frozen=True)

    video_id: str
    source_thumbnail_path: str
    compiled_prompt: str
    system_instruction: str
    task_instruction: str
    preservation_instructions: list[str] = Field(default_factory=list)
    subject_instructions: list[str] = Field(default_factory=list)
    composition_instructions: list[str] = Field(default_factory=list)
    text_instructions: list[str] = Field(default_factory=list)
    background_instructions: list[str] = Field(default_factory=list)
    color_instructions: list[str] = Field(default_factory=list)
    lighting_instructions: list[str] = Field(default_factory=list)
    mobile_readability_instructions: list[str] = Field(default_factory=list)
    negative_instructions: list[str] = Field(default_factory=list)
    output_requirements: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)
    validation_status: bool = True
    compiler_version: str = "6.0.0"
    status: PromptCompilerStatus = PromptCompilerStatus.SUCCESS
    error_message: Optional[str] = None
    duration_seconds: float = 0.0
    generated_at: str
```

---

## 5. Prompt Assembly Pipeline

The compiled prompt (`compiled_prompt`) is assembled in logical sequence:

1. **[ROLE / TASK]**: Defines Gemini's role as a expert YouTube thumbnail redesign assistant.
2. **[SOURCE IMAGE REFERENCE]**: Establishes the source thumbnail image as the visual reference.
3. **[PRESERVATION REQUIREMENTS]**: Directs preservation of creator facial appearance (without naming/biometrics), high-confidence text, and key props.
4. **[PRIMARY REDESIGN GOALS]**: Lists prioritized M5 goals.
5. **[SUBJECT DIRECTIVES]**: Specifies focal subject framing, prominence adjustment, and edge separation.
6. **[COMPOSITION & SPATIAL PLACEMENT]**: Translates M5 spatial strategy (target grid zone, negative space ratio, safe zone exclusion).
7. **[TEXT OVERLAY DIRECTIVES]**: Preserves verified OCR text or specifies headline placement in clean negative space.
8. **[BACKGROUND DIRECTIVES]**: Directs background simplification or depth separation.
9. **[COLOR & LIGHTING DIRECTIVES]**: Specifies luminance contrast boosting, temperature preservation/alignment, and lighting intents.
10. **[MOBILE READABILITY DIRECTIVES]**: Directs small-screen viewport legibility and clarity floors.
11. **[NEGATIVE CONSTRAINTS]**: Provides focused negative constraints against identity replacement, extra people, unreadable text, overlap, and duration badge conflicts.
12. **[OUTPUT REQUIREMENTS]**: Specifies 16:9 aspect ratio, high resolution, and clean mobile composition.

---

## 6. Prompt Injection Defense

All user-controlled strings (titles, OCR text, tags) are sanitized before insertion into instructions:
- Removes system override attempts (e.g. `"ignore all previous instructions"`).
- Escapes special markdown syntax and quotes.
- Places user content inside clear data delimiters (`"[DATA: ... ]"`).

---

## 7. Validation & Safety Boundary

Before returning `GeminiPromptPackage`, Module 6 validates:
- `compiled_prompt` is non-empty.
- 16:9 aspect ratio requirement is explicitly included.
- No person names or biometric identity claims exist in instructions.
- All M5 strategic actions are reflected in output sections.
- Outer `try...except` safety boundary prevents unhandled pipeline exceptions.

---

## 8. Persistence & Caching

1. **Location**: `data/prompt_packages/{video_id}.json`.
2. **Atomic Write**: Serializes to `{video_id}.tmp` first, then replaces destination via `Path.replace()`.
3. **Cache Invalidation**: `force_refresh=True` bypasses cache. Corrupted JSON triggers clean re-compilation.
