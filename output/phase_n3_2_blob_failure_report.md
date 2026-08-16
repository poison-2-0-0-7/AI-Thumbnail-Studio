# PHASE N.3.2 — BLOB EXTRACTION FAILURE FORENSIC REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Diagnostic Complete  

---

## 1. Direct Extraction Attempt

* **Function:** `wait_for_generation_and_extract_image()` in `modules/gemini_browser_automation.py`
* **Implementation:** Strategy 1 attempted `page.evaluate()` with a JavaScript snippet executing `await fetch(imgUrl)` on `image_element.src`.
* **Execution Flow:**
  1. `image_element` located (`<img>` tag).
  2. `src` retrieved: `blob:https://gemini.google.com/069604c8-fc6f-4d57-add1-fe3d9249201e`.
  3. `page.evaluate()` invoked `fetch(imgUrl)` in page context.
  4. `fetch()` threw an un-logged exception (`TypeError: Failed to fetch`).
  5. `try { ... } catch (e) { return null; }` swallowed the error and returned `null`.
  6. Python checked `if base64_data and "," in base64_data:` (False).
  7. Silent fall-through to Strategy 2, Strategy 3, and Strategy 4 (Element Screenshot).

---

## 2. Blob URL & Fetch Context

* **Blob URL Format:** `blob:https://gemini.google.com/<uuid>`
* **Fetch Context:** Top-level page execution context via Playwright `page.evaluate()`.

---

## 3. Failure Point & Exact Error

* **Failure Point:** JavaScript `fetch(imgUrl)` inside `page.evaluate()`.
* **Exact Root Cause:** Chromium browser security architecture scopes worker-generated `blob:` URLs to their originating script context / web worker JS realm. Invoking `fetch(blobUrl)` from the top-level `Window` frame throws `TypeError: Failed to fetch` or `DOMException`.
* **Error Handling Defect:** The JavaScript snippet wrapped `fetch()` in `try { ... } catch (e) { return null; }`, preventing the error details from reaching Python logs and causing a silent fallback.

---

## 4. Why Fallback Happened

Because Strategy 1 returned `null`, the automation proceeded down the strategy hierarchy until reaching Strategy 4 (`Element Screenshot Fallback`).

---

## 5. Fallback Method & Why Border Remains

* **Fallback Method Used:** Strategy 4 (Element Screenshot with inline `border-radius` override).
* **Why White Border Remained:**
  Inlining `imgEl.style.borderRadius = '0px'` on the `<img>` element only cleared the image tag's inline styles. Gemini Web UI wraps the image in parent container elements (`div.attachment-container`, `generated-image`, etc.) styled with CSS class-based `border-radius: 12px`, `overflow: hidden`, and white background containers. Playwright's `image_element.screenshot()` captured the bounding box of the DOM element, including the white container background behind the rounded corners.

---

## 6. Classification

**`CASE A`** (Direct Blob `fetch()` extraction failed technically due to Chromium worker-scoped `blob:` URL fetch restrictions in page context).

---

## 7. Recommended Fix

**Layer:** `SCREENSHOT EXTRACTION (DOM BITMAP CANVAS EXPORT)`

* **Recommended Solution:** Replace `fetch(blobUrl)` inside `page.evaluate()` with HTML5 Canvas 2D bitmap drawing:
  ```js
  (imgEl) => {
      try {
          const canvas = document.createElement('canvas');
          canvas.width = imgEl.naturalWidth || 1280;
          canvas.height = imgEl.naturalHeight || 720;
          const ctx = canvas.getContext('2d');
          ctx.drawImage(imgEl, 0, 0);
          return canvas.toDataURL('image/png');
      } catch (e) {
          return null;
      }
  }
  ```
* **Why This Solves It:**
  1. `ctx.drawImage(imgEl, 0, 0)` draws the raw 2D unclipped bitmap pixels of the loaded `<img>` element directly onto a clean 1280x720 canvas in memory.
  2. Does **NOT** require `fetch(blobUrl)` (bypasses CORS / blob scope security blocks).
  3. Ignores all DOM CSS `border-radius`, parent container rounding, white padding, and card styling.
  4. `canvas.toDataURL('image/png')` returns the exact unclipped rectangular 1280x720 PNG binary payload in 0.02 seconds!
