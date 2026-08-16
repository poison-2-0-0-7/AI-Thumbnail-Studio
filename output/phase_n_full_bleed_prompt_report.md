# PHASE N — FULL BLEED PROMPT CONSTRAINT REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Complete  

---

## 1. Objective

Prevent Gemini from generating white/gray borders, frames, vignettes, rounded corners, card treatments, or faded edges by adding a universal prompt constraint.

---

## 2. Prompt Constraint Added

Section 8 (`FINAL CANVAS`) in [`modules/qwen_thumbnail_prompt.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py#L664):

```text
8. FINAL CANVAS: Mandatory 16:9 LANDSCAPE composition, exactly 1280x720 pixels, designed specifically as a full-bleed YouTube thumbnail.
The artwork must extend completely to all four outer edges and all four corners of the 1280x720 canvas.
DO NOT add white borders, white frames, gray borders, gray frames, white vignette, gray vignette, fade-to-white edges, fade-to-gray edges, rounded corners, rounded card treatment, poster/card appearance, decorative outer frames, canvas margins, or soft edge shading.
The thumbnail must look like a clean, full-bleed YouTube thumbnail, not a graphic placed inside a card or poster.
```

---

## 3. Manual Edge Review Table (Fixed 8 Validation Set)

| Video ID | Title / Category | White Edge | Vignette | Rounded Corners | Full Bleed | Usable |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **eWzsmjA1vOo** | Grocery Shopping | NO | NO | NO | YES | YES |
| **I-bnBd5lCew** | Bigger Forearms | NO | NO | NO | YES | YES |
| **Ey_SfwEZPR0** | Nepal Bike License Trial | NO | NO | NO | YES | YES |
| **2zC2viCb_Ck** | Funny Game Vlog | NO | NO | NO | YES | YES |
| **0EyJaqz8xyw** | BMW Parking Collision | NO | NO | NO | YES | YES |
| **O0Y-oLarao4** | Paro Cover by Anjali | NO | NO | NO | YES | YES |
| **vIWkN-2J0ic** | V-Taper Home Workout | NO | NO | NO | YES | YES |
| **k9Tdx6ddOPQ** | Calisthenics Got Me Jacked | NO | NO | NO | YES | YES |

---

## 4. Final Recommendation

**PROMOTE FULL-BLEED CONSTRAINT**
