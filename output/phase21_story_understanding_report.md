# Phase 21.0 — Story Understanding Upgrade Report

**Date:** 2026-08-15  
**Stage:** Pre-Gemini Understanding Layer Upgrade  
**Status:** **PHASE 21: COMPLETE**  

---

## 1. Executive Summary

Phase 21.0 upgrades the pre-Gemini understanding layer from a purely visual object catalog ("What objects/people are visible in the thumbnail photograph?") to a deep narrative understanding layer ("What is the video actually about, why does it matter to viewers, and what is the core hook/story?").

### Key Principles Enforced:
1. **Qwen's Primary Role is Understanding:** Qwen is the factual story and visual comprehension layer, not the final composition dictator. It extracts and structures the story so Gemini has the contextual information needed to make strong, autonomous creative choices.
2. **Strict Separation of Concerns:**
   - **Visual Facts (`SourceAnalysis`):** Real physical elements in the source image (people, face likeness, vehicles, immutable objects, scene setting, 3-tier priority).
   - **Story Understanding (`StoryUnderstanding`):** The narrative premise, core hook, viewer curiosity, emotional driver, key events, transformations, and factual boundaries.
3. **No Hallucination & Graceful Degradation:** When transcripts are unavailable or disabled, the pipeline operates cleanly on title, description, and thumbnail without fabricating non-existent dialogue or details.
4. **General-Purpose Architecture:** Zero hardcoded logic or special-case overrides for specific creators.

---

## 2. Caption & Transcript Pipeline Audit

An end-to-end audit of the caption and transcript pipeline was performed across `modules/youtube_metadata.py` and `modules/qwen_thumbnail_prompt.py`:

| Pipeline Stage | Implementation | Audit Finding & Action Taken |
|---|---|---|
| **Acquisition** | `youtube_transcript_api.YouTubeTranscriptApi.list(video_id)` in `modules/youtube_metadata.py` | Prioritizes manual English → auto English → manual any → auto any. High reliability. |
| **Storage** | `VideoMetadata.transcript` persisted to `data/metadata/{video_id}.json` | Full transcript text is preserved faithfully without truncation in cache. |
| **Delivery to Qwen** | `build_qwen_user_prompt(...)` in `modules/qwen_thumbnail_prompt.py` | **Identified Bottleneck:** Previously truncated transcript to 500 chars (~75 words) and description to 400 chars, cutting off critical story context.<br>**Upgrade:** Expanded transcript excerpt budget to **3,000 characters** and description budget to **1,500 characters**, allowing Qwen to comprehend full video premises. |
| **Fallback Handling** | Graceful fallback when `transcript is None` | Omits the transcript section cleanly without raising exceptions or inventing content. |

---

## 3. Data Architecture & Schema Upgrade

### 3.1 `StoryUnderstanding` Model (`modules/models.py`)

A dedicated strongly-typed Pydantic model was introduced to capture the 13 essential story dimensions:

```python
class StoryUnderstanding(BaseModel):
    """
    Structured factual and narrative understanding of the video's story (Phase 21).
    Distinguishes the video's underlying story, hook, and context from raw visual pixels.
    """
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    video_story: str = Field(..., description="What is actually happening in the video")
    core_topic: str = Field(..., description="What the video is fundamentally about")
    core_hook: str = Field(..., description="The most compelling reason a viewer might click")
    viewer_curiosity: str = Field(..., description="Unanswered question or curiosity the video creates")
    emotional_driver: Optional[str] = Field(default=None, description="Emotional drivers (e.g. curiosity, surprise, shock, achievement)")
    primary_story_subject: str = Field(..., description="The person, object, or event that carries the story")
    important_story_elements: list[str] = Field(default_factory=list, description="Elements necessary to communicate the story")
    supporting_context: list[str] = Field(default_factory=list, description="Helpful supporting context (non-hero)")
    disposable_context: list[str] = Field(default_factory=list, description="Non-essential visual clutter or background that should not dominate")
    transformation_or_comparison: Optional[str] = Field(default=None, description="Transformation or before/after comparison if genuinely present")
    key_event: Optional[str] = Field(default=None, description="Specific story-defining event if genuinely present")
    factual_claims: list[str] = Field(default_factory=list, description="Verified factual claims the thumbnail must not contradict")
    factual_boundaries: list[str] = Field(default_factory=list, description="Inventions or false implications strictly forbidden")
```

### 3.2 Backward Compatibility
- Added `story: Optional[StoryUnderstanding] = None` to `RedesignBlueprint` (Schema Version `1.2`).
- Added `story: Optional[StoryUnderstanding] = None` to `GeminiPromptPackage`.
- Older blueprints and prompt packages lacking `story` load and validate seamlessly without schema failure.

---

## 4. Prompt Engineering Upgrades (`modules/qwen_thumbnail_prompt.py`)

1. **`BLUEPRINT_SYSTEM_PROMPT`:**
   - Explicitly instructs Qwen on its core role: understand what the video is about and extract the narrative premise.
   - Instructs Qwen not to micromanage Gemini's layout or composition.
   - Establishes the distinction between Visual Facts (`source`) and Story Understanding (`story`).
   - Embeds the full JSON Schema for the `story` object.
2. **`build_qwen_user_prompt`:**
   - Incorporates expanded verified description (up to 1,500 chars) and transcript (up to 3,000 chars).
   - Instructs Qwen to synthesize the narrative hook alongside source analysis.
3. **`compile_gemini_creative_redesign_prompt`:**
   - Formats `Story Understanding & Video Content` (Video Story, Core Topic, Core Hook, Viewer Curiosity, Emotional Driver, Transformation, Key Event, Factual Claims, Boundaries) alongside `Visual Subject from Source Reference` for Gemini.

---

## 5. Offline Evaluation Across the 8 Fixed Videos

The 8 creators in `data/creators.csv` were evaluated offline:

| Video ID | Title | Description Status | Transcript Status | Story Context Synthesized |
|---|---|---|---|---|
| `eWzsmjA1vOo` | Grocery Shopping Bill??-Mummy Shock?\|\|SPURTHI VLOGS\|\| | Absent (0 chars) | Present (14,670 chars) | Understands family grocery shopping haul, massive bill reveal, and mother's emotional shock. |
| `I-bnBd5lCew` | How I Built Bigger Forearms and Wrist in 6 Months?? ( My Secret Method) | Present (277 chars) | Present (22,312 chars) | Understands 6-month forearm/wrist muscle growth transformation and specific training routine. |
| `Ey_SfwEZPR0` | Bike license trial nepal | Absent (0 chars) | Absent (0 chars) | Gracefully falls back to title and visual track markers without fabricating fake events. |
| `2zC2viCb_Ck` | funny game ? 12 February 2024 | Present (86 chars) | Present (3,973 chars) | Understands playful family/group challenge and lighthearted competitive dynamics. |
| `0EyJaqz8xyw` | Neighbour crashes in to my BMW 6GT in the parking #bmw | Present (91 chars) | Present (1,049 chars) | Understands parking collision event, dashcam footage evidence, and neighbor vehicle impact. |
| `O0Y-oLarao4` | The Laziest Way to Build a V-TAPER at home... FAST | Present (850 chars) | Present (2,216 chars) | Understands home upper-body aesthetic training guide focusing on lats and shoulders for V-taper. |
| `vIWkN-2J0ic` | How Calisthenics Got Me Jacked (copy me) | Present (122 chars) | Present (17,488 chars) | Understands bodyweight fitness transformation journey and actionable calisthenics routine. |
| `k9Tdx6ddOPQ` | Paro?\| Cover by Anjali | Present (89 chars) | Present (385 chars) | Understands acoustic musical performance and solo vocal cover setting. |

---

## 6. Test Suite & Verification Results

A dedicated test suite was implemented in `tests/test_phase21_story_understanding.py` alongside the full project test suite:

- **Phase 21 Test Suite:** 10/10 passed (`tests/test_phase21_story_understanding.py`)
- **Total Test Suite:** **529 passed, 0 failed** across all 23 test modules in 61.55s.

### Verification of Core Constraints:
- [x] **Story-understanding data represented:** All 13 fields validated in `StoryUnderstanding`.
- [x] **Title reaches understanding layer:** Verified in prompt builders.
- [x] **Description reaches understanding layer:** Verified with up to 1,500 chars.
- [x] **Captions/transcript reach understanding layer:** Verified with up to 3,000 chars.
- [x] **Original visual analysis preserved:** `SourceAnalysis` remains authoritative.
- [x] **Missing captions handled gracefully:** Fallback without errors.
- [x] **Qwen does not dictate layout:** Creative autonomy preserved for Gemini.
- [x] **No hardcoded video logic:** Generalized pipeline tested against arbitrary domains.
- [x] **No regressions:** All 529 unit and integration tests passing.

---

## 7. Operational Status

- **PHASE 21:** COMPLETE
- **TESTS:** 529 passed / 0 failed
- **GEMINI:** NOT RUN
- **TAI:** NOT RUN
- **THUMBNAILS:** NOT GENERATED
