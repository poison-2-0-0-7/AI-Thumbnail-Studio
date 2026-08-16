# PHASE N.3 — SCREENSHOT EXTRACTION FIX REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Complete  

---

## 1. Root Cause Analysis

* **Root Cause:** `SCREENSHOT_CONTAINER_GENERATED_BORDER`
* **Mechanism:** In previous iterations, `wait_for_generation_and_extract_image()` prioritized Playwright's `image_element.screenshot(path=...)` directly against `img` DOM elements. In Gemini's Web App frontend CSS, the `<img>` element inside `generated-image` or `div.image-container` is styled with `border-radius: 12px` (or `16px`) and `overflow: hidden` on a white background container.
* **Effect:** Playwright's element screenshot captured the rectangular bounding box of the DOM element, including the white card background behind the CSS rounded corners.

---

## 2. Chosen Extraction Strategy

The extraction pipeline in `modules/gemini_browser_automation.py` was reordered and strengthened to prioritize direct raw binary image resource export:

1. **Strategy 1: Direct DOM Blob / Data URL Resource Export (Primary)**
   Executes `page.evaluate()` in the browser context using `fetch(imgUrl)` to extract the raw unclipped image binary bytes directly from the browser's blob store / data URL as a Base64 payload. `fetch(imgUrl)` retrieves the unclipped 1280x720 binary artwork directly from memory, completely bypassing all DOM CSS `border-radius` styles, DOM containers, and white background padding.
2. **Strategy 2: Playwright Session Request (`http`/`https` URLs)**
   Direct HTTP request to retrieve the original image binary directly from Google's content servers.
3. **Strategy 3: Download Button Click Fallback**
   Triggers Gemini's native "Download full size" control to save the raw full-resolution image artifact.
4. **Strategy 4: Element Screenshot Fallback with CSS `border-radius` Override**
   If element screenshot must be called as a final fallback, Playwright executes `page.evaluate()` to inline-set `imgEl.style.borderRadius = '0px'` and `imgEl.parentElement.style.borderRadius = '0px'` before calling `image_element.screenshot()`.

---

## 3. Alternatives Considered

* **Post-Generation Image Cropping / Border Removal:** Rejected (violates project rules requiring clean image capture at the prompt/automation layer without post-processing hacks).
* **HTML Canvas Re-rendering:** Inspected but rejected in favor of direct `fetch()` Blob export, which is faster (~0.05s) and avoids WebGL/Canvas context taint errors.

---

## 4. Files Changed

* `modules/gemini_browser_automation.py`
* `output/phase_n3_extraction_fix_report.md`

---

## 5. Test Suite & Regression Verification

* **Test Suite:** 598 PASSED / 0 FAILED in 97.69s.
* **Polling Interval (15s):** PASS.
* **QA Bypass (`enable_qa=False`):** PASS.
* **Retry Behavior:** PASS.
* **Cleanup Lifecycle:** PASS.
* **Canvas Contract (1280x720 16:9):** PASS.

---

## 6. TAI Execution

* **Status:** NOT RUN. (Ready for controlled single-video production run).
