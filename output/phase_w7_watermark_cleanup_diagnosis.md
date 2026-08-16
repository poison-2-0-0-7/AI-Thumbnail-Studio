# PHASE W.7 — WATERMARK CLEANUP DIAGNOSIS REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Diagnosis Complete (Read-Only)  

---

## 1. Test Image & Artifact Inspection

* **Test Image:** `Ey_SfwEZPR0.png` (1280x720 RGBA, 16:9).
* **Raw Gemini Image Path:** `data/experiments/w4/original.png` (untouched raw output).
* **Current Cleaned Output Path:** `data/experiments/w4/cleaned_preview.png`.
* **Current Mask Path:** `data/experiments/w4/detected_mask.png`.
* **Visible Artifact:** A low-contrast, grey/blurred/smeared 105x70 rectangular patch in the bottom-right corner of the cleaned thumbnail.

---

## 2. Forensic Pixel & Mask Analysis

* **Actual Gemini Logo Mark Feature Bounds:**
  - `x = 1172, y = 641, width = 72, height = 42` (Area: `3,024 pixels`).
* **W.5 Generated Mask Bounding Box:**
  - `x = 1170, y = 640, width = 105, height = 70` (Area: `7,350 pixels`).
* **Mask Type Used in W.5:** **Solid Rectangular Box** (`cv2.rectangle(roi_mask, (px1, py1), (px2, py2), 255, -1)`).
* **Mask Assessment:** **TOO LARGE (SOLID RECTANGLE OVER-MASKING)**.
  - The W.5 detector identified contour points but then filled the entire bounding box with a solid white rectangle of `105 x 70` pixels.
  - This masked out **4,326 pixels of legitimate surrounding background image artwork** (background gradients, textures, and natural colors) that did not contain any watermark logo pixels.

---

## 3. Why `cv2.inpaint` Produced a Grey/Blurred Patch

* **Inpainting Mechanics:** OpenCV `cv2.inpaint` (Telea / Navier-Stokes) interpolates boundary pixel values inward across masked regions.
* **Effect of Large Solid Rectangles:** When forced to interpolate across a large 105x70 solid rectangle, boundary pixels are averaged across a wide span. This flattens local background gradients and textures, dropping the patch standard deviation from `28.57` (original) down to `18.73` (smeared grey patch).

---

## 4. Root Cause Classification

**A. MASK PROBLEM** (Solid rectangle over-masking) combined with **C. INPAINTING PARAMETER PROBLEM** (Applying `inpaintRadius=3` across a solid box).

---

## 5. Recommended Best Free Local Fix

1. **Tight Contour Masking:** In `modules/gemini_mark_cleanup.py`, replace solid rectangular box filling (`cv2.rectangle`) with tight contour drawing (`cv2.drawContours(roi_mask, valid_contours, -1, 255, -1)`) followed by a tight 2-3px morphological dilation (`cv2.dilate`).
2. **Inpainting Radius Tuning:** Reduce inpainting radius to `inpaintRadius=1` or `2`.
3. **Expected Result:** Watermark pixels are erased cleanly while 4,300+ background pixels remain untouched, restoring natural background texture without grey or blurred smudging.

---

## 6. Performance & Production Safety Audit

* **Performance Impact:** Zero performance penalty (runtime remains `< 0.02` seconds).
* **Production Code:** UNCHANGED.
* **Tests:** UNCHANGED.
* **TAI / Gemini API:** UNCALLED / UNRUN.
