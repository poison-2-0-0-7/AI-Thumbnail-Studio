# PHASE N.1 — BORDER FIX REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Complete  

---

## 1. Root Cause Analysis

Investigation revealed why the previous Phase N prompt edit did not prevent Gemini from baking white outer borders and rounded-corner card frames into generated outputs:

1. **Production Version Mismatch:** Phase N added full-bleed constraints to `compile_gemini_prompt_from_blueprint` (used for legacy prompt versions `1.0`/`1.1`/`phase10`). However, in production mode (`prompt_version="phase24"`), `generate_gemini_prompt()` calls `compile_gemini_creative_redesign_prompt()`.
2. **Missing Constraints in `phase24` Compiler:** `compile_gemini_creative_redesign_prompt()` lacked the full-bleed canvas section, prohibitions against white/gray borders or card frames, and instructions preventing reference image border inheritance.
3. **Graphic Design Interpretation:** Phrases like `"professional YouTube thumbnail"` without explicit outer edge prohibitions led Gemini to apply a stylish graphic card container with rounded corners and a white background margin.

---

## 2. Conflicting Prompt Instructions

* **Identified Conflict:** Encouraging an "intentionally designed YouTube graphic" without restricting outer edge transformations allowed Gemini to treat the canvas as a framed card.
* **Resolution:** Strengthened Section 8 in both compilers to explicitly mandate rectangular edge-to-edge rendering and prohibit outer edge fading, glowing, framing, or rounded corner padding.

---

## 3. Prompt Architecture & Code Changes

Both `compile_gemini_creative_redesign_prompt` and `compile_gemini_prompt_from_blueprint` in `modules/qwen_thumbnail_prompt.py` were updated with the universal full-bleed directive:

```text
CANVAS SPECIFICATION & FULL-BLEED REQUIREMENT
Target canvas: 1280x720 16:9 widescreen landscape.
FULL-BLEED CANVAS REQUIREMENT: The thumbnail artwork MUST extend completely to all four outer edges and all four corners of the canvas. The outermost pixels must contain actual thumbnail artwork or background scene. ABSOLUTELY DO NOT create or leave any outer frame, border, margin, padding, rounded corners, rounded card treatment, poster/card appearance, white/gray/black frame, white/gray outer glow, fade-to-white/gray edges, or edge shading. Do not reproduce any border, frame, rounded-corner treatment, white edge, or card-like presentation from the reference image. The corners must contain actual background pixels, not white rounded-corner padding.
```

---

## 4. Reference Image Protection

Added explicit prohibition against copying source image borders:
`"Do not reproduce any border, frame, rounded-corner treatment, white edge, or card-like presentation from the reference image."`

---

## 5. Final Prompt Verification & 8-Video Check

Verified across all 8 fixed validation subjects:
1. `eWzsmjA1vOo`: PASS (Full-bleed section present)
2. `I-bnBd5lCew`: PASS (Full-bleed section present)
3. `Ey_SfwEZPR0`: PASS (Full-bleed section present)
4. `2zC2viCb_Ck`: PASS (Full-bleed section present)
5. `0EyJaqz8xyw`: PASS (Full-bleed section present)
6. `O0Y-oLarao4`: PASS (Full-bleed section present)
7. `vIWkN-2J0ic`: PASS (Full-bleed section present)
8. `k9Tdx6ddOPQ`: PASS (Full-bleed section present)

---

## 6. Test Suite Results

* **Full Test Suite:** 598 PASSED / 0 FAILED in 123.41s.
* **Prompt Unit Tests:** 30 PASSED / 0 FAILED.

---

## 7. Files Changed

* `modules/qwen_thumbnail_prompt.py`
* `tests/test_phase23_gemini_prompt_redesign.py`
* `scratch/verify_phase_n1_prompts.py`
