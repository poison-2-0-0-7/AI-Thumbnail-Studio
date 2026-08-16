# PHASE N.2 — BORDER ROOT CAUSE FORENSIC REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Complete (Diagnostic Only)  

---

## 1. Raw Capture Audit

* **Raw Capture File:** `data/generated_thumbnails/Ey_SfwEZPR0/attempt_001.png`
* **Raw Dimensions:** 1280x720 pixels (16:9 landscape)
* **Border Present in Raw Capture:** YES

---

## 2. Pixel Evidence

Empirical pixel analysis of `attempt_001.png` revealed:

| Position | Coordinates (x, y) | RGB Value | Visual Feature |
| :--- | :---: | :---: | :--- |
| Top-Left Corner | `(0, 0)` | `(253, 252, 252)` | White corner padding |
| Top-Right Corner | `(1279, 0)` | `(253, 252, 252)` | White corner padding |
| Bottom-Left Corner | `(0, 719)` | `(253, 252, 252)` | White corner padding |
| Bottom-Right Corner | `(1279, 719)` | `(253, 252, 252)` | White corner padding |
| Top-Mid Edge | `(640, 0)` | `(255, 255, 255)` | Pure white top margin |
| Left-Mid Edge | `(0, 360)` | `(182, 179, 174)` | Actual artwork edge |
| Center Canvas | `(640, 360)` | `(213, 210, 199)` | Actual artwork center |

* **Analysis:** The top row (y=0) contains 1,280/1,280 white pixels (`>240 RGB`). The top-left 20x20 corner box contains 400/400 white pixels (`>240 RGB`). Meanwhile, at y=360 (canvas mid-height), only 9/1,280 pixels are white.

---

## 3. Screenshot Target & DOM Analysis

* **Selected DOM Element:** `image_element` (the `<img>` element targeted by `GENERATED_IMAGE_SELECTORS`).
* **Extraction Strategy Used:** Direct Element Screenshot (`image_element.screenshot(path=str(dest_path))`).
* **DOM Container Mechanics:**
  Gemini Web UI wraps the generated `<img>` tag in a card component styled with CSS `border-radius: 12px` (or `16px`), `overflow: hidden`, and a white background container (`#ffffff` / `#f8f9fa`).
* **Playwright Screenshot Behavior:**
  When `image_element.screenshot()` captures the rectangular bounding box of a DOM `<img>` element styled with CSS `border-radius`, Playwright captures the square bounding box. The CSS rounded corners clip the rendered image, exposing the white DOM container background behind the four corners of the element bounding box.

---

## 4. Wrapper vs. Image & Canvas Normalization

* **Wrapper vs Image Target:** The extraction code targets the `<img>` element directly, but because Gemini's Web UI applies CSS `border-radius` to the `<img>` tag, element screenshot captures the clipped DOM presentation rather than the raw underlying image binary.
* **Canvas Normalization (`modules/canvas_contract.py`):**
  `normalize_candidate_canvas()` received `attempt_001.png` at 1280x720 and saved it cleanly. Canvas normalization did NOT introduce the border; the border was present in the raw captured image.

---

## 5. Gemini Prompt Verification

* **Phase N.1 Instruction Present:** YES (`FULL-BLEED CANVAS REQUIREMENT` was sent in compiled prompt).
* **Prompt Effectiveness:** Prompt constraints cannot override Gemini Web UI's frontend CSS stylesheet (`border-radius`), which styles DOM elements post-generation.

---

## 6. ROOT CAUSE CLASSIFICATION

**`SCREENSHOT_CONTAINER_GENERATED_BORDER`**

---

## 7. Recommended Fix Layer

**Fix Layer:** `SCREENSHOT EXTRACTION`

* **Recommended Fix Strategy:**
  1. **Primary Blob / Data URL Export:** Extract the raw image binary directly from `image_element` via `fetch()` / DOM blob URL conversion / canvas export before falling back to `image_element.screenshot()`.
  2. **DOM CSS Override (if screenshot is used):** Set `image_element.style.borderRadius = '0px'` and `image_element.parentElement.style.borderRadius = '0px'` in Playwright before taking `image_element.screenshot()`.
