# PHASE N.3.5.2 — CANVAS HANDOFF & STALE CANDIDATE DIAGNOSTIC REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Diagnostic Complete (Read-Only)  

---

## 1. Image Detection Mechanics

* **Polling Detection:** In `wait_for_generation_and_extract_image()` (lines 730–750), Python executes `page.locator(selector)` for `selector` in `GENERATED_IMAGE_SELECTORS`.
* **Locator Assignment:** `image_element` stores `imgs.nth(count - 1)` (a Playwright `Locator` object).

---

## 2. Element Handoff & Why `image_element is null`

* **Execution Flow:**
  1. Python confirms `IMAGE_ELEMENT_FOUND: YES` because `image_element` (the `Locator` object) is not `None`.
  2. Python calls `page.evaluate(js_code, image_element)`.
  3. Playwright evaluates the `Locator` selector string (`div.attachment-container.generated-images img`, etc.) against the DOM at the instant of evaluation.
  4. Because Gemini's Web UI modifies container CSS classes or DOM structure post-generation, re-evaluating the selector string in `page.evaluate()` resolves to zero elements and passes `null` to `(imgEl) => { ... }`.
  5. JavaScript executes `if (!imgEl) return { status: "error", stage: "CANVAS_LOAD", message: "image_element is null" };`.
  6. Python receives `{ status: "error", stage: "CANVAS_LOAD", message: "image_element is null" }` and logs `CANVAS_EXTRACTION=FAILURE stage=CANVAS_LOAD EXACT_ERROR=image_element is null`.
* **Handoff Classification:** **`Case B`** (Python passes a Playwright `Locator` string query where a persistent DOM `ElementHandle` or direct `locator.evaluate()` is required).

---

## 3. Image Element Validity in DOM

* **Validity During Polling:** During polling (lines 780–781), Python calls `page.evaluate("(img) => ({ nw: img.naturalWidth, nh: img.naturalHeight, complete: img.complete })", image_element)` and receives `nw=1280, nh=720, complete=True`.
* **Conclusion:** The `<img>` element is physically valid and rendered in browser memory, but the `Locator` handle loses selector reference when `page.evaluate()` re-queries the DOM.

---

## 4. Canvas Implementation Audit

* **Canvas Code:**
  ```js
  const canvas = document.createElement('canvas');
  canvas.width = nw;
  canvas.height = nh;
  const ctx = canvas.getContext('2d');
  ctx.drawImage(imgEl, 0, 0, nw, nh);
  const dataUrl = canvas.toDataURL('image/png');
  ```
* **Execution:** If `imgEl` is properly handed off as an active DOM `ElementHandle`, `ctx.drawImage` draws the unclipped 2D bitmap directly onto the canvas.

---

## 5. Fallback Status

* **DOM Screenshot Fallback:** **DISABLED** for diagnostic testing.
* **Canvas Failure:** Hard failure (fails loudly with stage logging).

---

## 6. Stale Candidate Persistence Forensics

* **Empirical Evidence:**
  - `data/generated_thumbnails/Ey_SfwEZPR0.png` timestamp: `2026-08-16T14:03:21 UTC`
  - `data/generated_thumbnails/Ey_SfwEZPR0/attempt_001.png` timestamp: `2026-08-16T14:03:21 UTC`
* **Mechanism:**
  The image file `attempt_001.png` was created on a previous run (at 14:03:21 UTC via fallback screenshotting). When subsequent runs failed Canvas extraction, `attempt_001.png` remained on disk. In `modules/thumbnail_generation_controller.py`, `rank_and_select_best_candidate()` picked the existing `attempt_001.png` from disk, and `shutil.copy2()` copied the stale image to `data/generated_thumbnails/Ey_SfwEZPR0.png`.
* **Can Failed Run Persist Artifact:** **YES**. If an uncleaned `attempt_*.png` file exists from an earlier run, the controller's candidate selection copies it over even when all current Gemini attempts fail.

---

## 7. Recommended Fixes

1. **Extraction Layer Fix (`modules/gemini_browser_automation.py`):**
   Obtain a persistent `ElementHandle` during polling (`element_handle = last_img.element_handle()`) or execute `image_element.evaluate(js_code)` directly on the locator handle so Playwright evaluates against the exact locked DOM node without re-querying selector strings.
2. **Controller Persistence Fix (`modules/thumbnail_generation_controller.py`):**
   When `force_refresh=True` or before starting fresh attempts, delete old attempt output files in `data/generated_thumbnails/<video_id>/` so stale artifacts from prior runs cannot be selected or persisted if current attempts fail.
