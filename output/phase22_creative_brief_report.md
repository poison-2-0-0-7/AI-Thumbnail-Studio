# Phase 22.0 — Qwen Creative Brief Architecture Report

**Date:** 2026-08-15  
**Stage:** Creative Brief Architecture & Gemini Art-Direction Layer  
**Status:** **PHASE 22: COMPLETE**  

---

## 1. Executive Summary & Architectural Overview

Phase 22.0 establishes the **Creative Brief Architecture**, formalizing the role of Qwen3-VL as the **understanding, interpretation, and informing engine** (`UNDERSTAND -> INTERPRET -> INFORM`) while preserving Gemini's role as the **autonomous creative designer and compositor**.

```
[YouTube Video + Thumbnail Source]
                 │
                 ▼
     ┌────────────────────────┐
     │   Qwen3-VL (Phase 22)  │  ==> UNDERSTAND • INTERPRET • INFORM
     │   Creative Brief Layer │      (Extracts story, hook, hero, opportunities,
     └───────────┬────────────┘       factual boundaries, non-prescriptive text idea)
                 │
                 ▼
     ┌────────────────────────┐
     │ Structured Brief (JSON)│  ==> Non-prescriptive creative input
     └───────────┬────────────┘
                 │
                 ▼
     ┌────────────────────────┐
     │      Google Gemini     │  ==> CREATIVE DESIGNER & COMPOSITOR
     │   (Phases 23+ Ahead)   │      (Autonomously decides layout, crop, scale,
     └────────────────────────┘       lighting, typography styling, visual balance)
```

---

## 2. Core Design Principles Enforced

### 2.1 Qwen's Role vs Gemini's Role
- **Qwen is NOT a Layout Engine or Compositor:** Qwen does not prescribe rigid coordinates, exact crop rectangles, forced subject placements (left vs right), fixed typefaces, or deterministic pixel constraints.
- **Gemini is the Creative Designer:** Gemini uses the deep narrative brief and authentic visual reference to make professional composition, framing, contrast, and layout decisions.

### 2.2 Factual Visual Reference vs Composition Template
- **The Original Thumbnail is a Factual Visual Reference:** It provides authentic facial identity, skin tone, clothing, vehicle make/model, real objects, and real physical scene context.
- **The Original Thumbnail is NOT a Sacred Composition Template:** Its original wide framing, centered or un-dramatic placement, poor lighting, or clutter are fully subject to creative redesign by Gemini.

### 2.3 Asset Semantics Distinction
- **Hero Asset:** The focal person, object, or collision event that deserves visual dominance to communicate the video hook.
- **Tier-1 Preservation Elements:** Authentic real-world elements that must remain truthful and un-hallucinated. (Not all Tier-1 elements are forced to be giant heroes simultaneously).
- **Supporting Context:** Helpful scene setting (e.g. road markings, background crowd, test cones) that can be de-emphasized, softened, or cropped.

---

## 3. Creative Brief Data Model & Schema

### 3.1 `CreativeBrief` and `TextOpportunity` Models (`modules/models.py`)

```python
class TextOpportunity(BaseModel):
    """
    Non-prescriptive text overlay opportunity analysis (Phase 22).
    Evaluates whether text adds value and what concept it should convey without forcing rigid styling or placement.
    """
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    should_use_text: bool = False
    text_idea: Optional[str] = Field(default=None, description="The concept or message the text should convey")
    suggested_text: Optional[str] = Field(default=None, description="Optional brief wording suggestion derived strictly from verified context")
    reason: Optional[str] = Field(default=None, description="Why text is or is not recommended")


class CreativeBrief(BaseModel):
    """
    Structured General-Purpose Creative Brief for Gemini (Phase 22).
    Role: UNDERSTAND -> INTERPRET -> INFORM.
    Does NOT prescribe exact coordinates, crop rectangles, fonts, or rigid composition.
    """
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    # 1. Narrative & Story Understanding
    story: str = Field(..., description="What is happening in the video")
    core_topic: str = Field(..., description="What the video is fundamentally about")
    core_hook: str = Field(..., description="The strongest viewer-facing hook")
    viewer_curiosity: str = Field(..., description="What should make the viewer want to click")
    emotional_driver: Optional[str] = Field(default=None, description="Emotional response that naturally fits the story")

    # 2. Visual Hierarchy & Elements
    hero_subject: str = Field(..., description="Person, object, or event that deserves visual priority")
    supporting_story_elements: list[str] = Field(default_factory=list, description="Additional visual elements that help explain the story")
    non_essential_elements: list[str] = Field(default_factory=list, description="Information that can be visually de-emphasized or removed")

    # 3. Dynamic Narrative Structure
    story_relationships: list[str] = Field(default_factory=list, description="Genuinely supported relationships (e.g. before->after, action->consequence, problem->solution)")
    visual_opportunities: list[str] = Field(default_factory=list, description="Non-mandatory visual concepts/angles that could communicate the story")

    # 4. Text Direction (Non-Prescriptive)
    text_opportunity: Optional[TextOpportunity] = None

    # 5. Factual Guardrails
    factual_must_preserve: list[str] = Field(default_factory=list, description="Authentic elements that must remain truthful")
    factual_prohibitions: list[str] = Field(default_factory=list, description="Inventions or misleading claims strictly forbidden")
```

### 3.2 Backward Compatibility & Pipeline Upgrades
- `RedesignBlueprint` schema upgraded to `v1.3` with `creative_brief: Optional[CreativeBrief] = None`.
- Added property `effective_creative_brief` on `RedesignBlueprint` and `GeminiPromptPackage`: automatically synthesizes a complete `CreativeBrief` from `StoryUnderstanding` + `SourceAnalysis` whenever legacy blueprints without an explicit brief are processed.
- `compile_gemini_creative_redesign_prompt` formats the structured `Story Understanding & Creative Brief for Gemini` block.

---

## 4. Offline Creative Briefs for the 8 Fixed Validation Videos

### Video 1: `eWzsmjA1vOo` — Grocery Shopping Bill (Mummy Shock)
- **What is this video about?** Family grocery shopping haul and unexpected billing shock.
- **What is the click hook?** The dramatic moment of shock when viewing the unexpectedly large grocery bill.
- **What should Gemini understand immediately?**
  - *Story:* A mother and daughter go grocery shopping and are completely shocked at the checkout bill total.
  - *Hero Subject:* Mummy's stunned/shocked facial expression reacting to the grocery bill.
- **What must remain factual?** Authentic mother/daughter identities and face likeness; real supermarket setting.
- **Factual Prohibitions:** Do not invent fake emergency or disaster context; do not alter identities.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Emphasize mother's shocked face in foreground with grocery cart or receipt visible; comedic shock framing.
  - *Text Direction:* Convey billing shock (e.g. `"BILL SHOCK!"`).

---

### Video 2: `I-bnBd5lCew` — Bigger Forearms and Wrist in 6 Months
- **What is this video about?** 6-month forearm and wrist hypertrophy training guide.
- **What is the click hook?** Visible forearm vascularity and size transformation achieved through specific overlooked exercises.
- **What should Gemini understand immediately?**
  - *Story:* A fitness creator reveals his specialized training routine and techniques that built significantly bigger forearms and wrists over 6 months.
  - *Hero Subject:* Muscular, vascular forearm and wrist flexed in high definition.
- **What must remain factual?** Creator's authentic muscular physique and skin tone; real gym equipment context.
- **Factual Prohibitions:** Do not invent exaggerated CGI alien veins; do not alter creator identity.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Extreme close-up on forearm vascularity; highlighted training contraction.
  - *Text Direction:* Highlight the 6-month timeframe (e.g. `"6 MONTHS"`).

---

### Video 3: `Ey_SfwEZPR0` — Bike License Trial Nepal
- **What is this video about?** Motorcycle driving license trial test in Nepal.
- **What is the click hook?** The high-stakes figure-8 riding test where putting a foot down means instant failure.
- **What should Gemini understand immediately?**
  - *Story:* A rider in Nepal navigates the official motorcycle license trial examination track, specifically the tricky figure-8 obstacle course.
  - *Hero Subject:* Woman rider on black commuter motorcycle executing the sharp curve on the figure-8 track.
- **What must remain factual?** Authentic rider identity and helmet; real motorcycle model; official Nepal trial track markings.
- **Factual Prohibitions:** Do not depict a high-speed stunt or crash; do not alter motorcycle to sports bike.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Dynamic low-angle action shot focusing on motorcycle tire cornering along yellow line; tense focus on rider balance.
  - *Text Direction:* Clarify high-stakes motorcycle license trial (e.g. `"LICENSE TRIAL"`).

---

### Video 4: `2zC2viCb_Ck` — Funny Game / Family Challenge
- **What is this video about?** Fun family party game challenge.
- **What is the click hook?** The chaotic, hilarious competitive moments and genuine group laughter.
- **What should Gemini understand immediately?**
  - *Story:* A group of family/friends participate in a fast-paced, humorous party challenge game with competitive, lighthearted stakes.
  - *Hero Subject:* Group of smiling/laughing participants actively competing in the game.
- **What must remain factual?** Authentic participant faces and identities; real friendly family atmosphere.
- **Factual Prohibitions:** Do not invent serious drama or danger; do not replace family with strangers.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Action snapshot of mid-game reaction with expressive open-mouth laughter; clean framing centering the game table.
  - *Text Direction:* Highlight funny party game (e.g. `"FUNNY GAME!"`).

---

### Video 5: `0EyJaqz8xyw` — Neighbour Crashes into BMW 6GT
- **What is this video about?** Parking garage accident collision captured on camera.
- **What is the click hook?** The shocking moment of vehicle collision and visual dent damage to the luxury car.
- **What should Gemini understand immediately?**
  - *Story:* A car owner captures dashcam/cctv footage of a careless neighboring driver backing into their parked BMW 6GT in a parking garage.
  - *Hero Subject:* Impact contact zone between the neighbor's vehicle bumper and the BMW 6GT side panel.
- **What must remain factual?** Authentic BMW 6GT model and color; real parking garage collision context.
- **Factual Prohibitions:** Do not add fake fire, smoke, or total devastation; do not change vehicle models.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Tight framing on the exact point of vehicle collision impact; high-contrast shot highlighting the BMW bodywork dent against clean paint.
  - *Text Direction:* Highlight neighbor crashing into BMW (e.g. `"CRASHED MY BMW!"`).

---

### Video 6: `O0Y-oLarao4` — Laziest Way to Build a V-TAPER at Home
- **What is this video about?** Time-efficient home workout guide for a wide V-taper back and shoulders.
- **What is the click hook?** Building a dramatic V-shaped upper body at home without hours in a commercial gym.
- **What should Gemini understand immediately?**
  - *Story:* A fitness coach demonstrates the most time-efficient home workout routine focusing on lats and shoulders to rapidly build a V-taper physique.
  - *Hero Subject:* Athlete demonstrating a wide V-taper back and broad shoulder silhouette.
- **What must remain factual?** Trainer's authentic physique and identity; realistic home workout equipment.
- **Factual Prohibitions:** Do not create anatomically distorted cartoon bodies; do not claim impossible 24-hour miracles.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* High-contrast rear lat-spread silhouette showing dramatic shoulder-to-waist ratio; split visual of exercise and physique.
  - *Text Direction:* Emphasize fast home V-taper method (e.g. `"HOME V-TAPER"`).

---

### Video 7: `vIWkN-2J0ic` — How Calisthenics Got Me Jacked
- **What is this video about?** Bodyweight calisthenics muscle building transformation journey.
- **What is the click hook?** Achieving a lean, muscular, athletic physique solely through calisthenics without weightlifting.
- **What should Gemini understand immediately?**
  - *Story:* A calisthenics athlete shares his complete physique transformation story and exact bodyweight training blueprint.
  - *Hero Subject:* Calisthenics athlete performing a powerful bodyweight movement (muscle-up or front lever).
- **What must remain factual?** Creator's authentic face, identity, and muscle tone; real calisthenics bar setting.
- **Factual Prohibitions:** Do not invent heavy gym barbell setting; do not generate fake bodybuilder body.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Dynamic outdoor bar hold demonstrating explosive upper body power; natural sunlight highlighting muscle separation.
  - *Text Direction:* Highlight calisthenics transformation (e.g. `"CALISTHENICS GAINS"`).

---

### Video 8: `k9Tdx6ddOPQ` — Paro Cover by Anjali
- **What is this video about?** Acoustic vocal and guitar song cover.
- **What is the click hook?** An expressive, emotive vocal performance of a trending song.
- **What should Gemini understand immediately?**
  - *Story:* A female vocalist performs an intimate acoustic cover of the popular song "Paro" with acoustic guitar accompaniment.
  - *Hero Subject:* Expressive female singer at the microphone with acoustic guitar.
- **What must remain factual?** Singer's authentic facial features and identity; acoustic musical instruments.
- **Factual Prohibitions:** Do not transform into pop concert stage; do not alter artist identity.
- **What can Gemini creatively decide?**
  - *Visual Opportunities:* Warm, atmospheric portrait focusing on singer's emotive facial expression near microphone; artistic studio lighting with soft bokeh.
  - *Text Direction:* Feature the song title and acoustic cover (e.g. `"PARO | COVER"`).

---

## 5. Testing & Verification Results

### Test Execution Summary
- **Phase 22 Tests (`tests/test_phase22_creative_brief.py`):** **12 passed / 0 failed**
- **Qwen Module Tests (`tests/test_qwen_thumbnail_prompt.py`):** **38 passed / 0 failed**
- **Phase 21 Tests (`tests/test_phase21_story_understanding.py`):** **10 passed / 0 failed**
- **Full Project Test Suite:** **541 passed / 0 failed** across all 24 test files in 62.53s.

### Specific Criteria Tested:
- [x] Complete creative brief representation (13 dimensions).
- [x] Missing optional information degradation.
- [x] Factual boundary preservation (`factual_must_preserve`, `factual_prohibitions`).
- [x] Story / hook separation.
- [x] Hero identification distinct from Tier-1 preservation union.
- [x] Supporting vs non-essential context separation.
- [x] Text opportunity analysis (non-prescriptive).
- [x] Creative freedom preservation (no rigid pixel coordinates or forced layouts).
- [x] General-purpose domain handling (zero hardcoded logic).
- [x] Full backwards and forwards compatibility.

---

## 6. Operational Status

- **PHASE 22:** COMPLETE
- **TESTS:** 541 passed / 0 failed
- **GEMINI:** NOT RUN
- **TAI:** NOT RUN
- **THUMBNAILS:** NOT GENERATED
