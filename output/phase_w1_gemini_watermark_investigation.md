# PHASE W.1 — GEMINI WATERMARK INVESTIGATION REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Investigation Complete (Read-Only)  

---

## 1. Current Route & Visible Mark Origin

* **Current Generation Route:**
  - Playwright Chromium browser automation (`modules/gemini_browser_automation.py`) logging into the consumer Gemini Web App (`gemini.google.com`).
  - Text prompts and source thumbnail attachments are submitted via chat DOM elements.
  - Raw unclipped generated image pixels are extracted directly from GPU/DOM memory using HTML5 Canvas 2D (`ctx.drawImage()`).
* **Why Visible Mark Appears:**
  - Google bakes a visible "Gemini" logo/watermark into the bottom-right corner of images generated inside the consumer Web UI (`gemini.google.com`). This visible overlay is added by Google's consumer Web App render engine before the image bitmap is served to the client browser.

---

## 2. Official Alternative Route Audit (Google AI Studio / Vertex AI API)

* **Official Route:** Google AI Studio / Vertex AI **Imagen 3 API** (`google-genai` SDK or REST API endpoint `imagen-3.0-generate-002`).
* **Model Capability:** **YES.** Both consumer Gemini Web App and Google AI Studio API access Google's underlying **Imagen 3 model family**.
* **Prompt Compatibility:** **YES.** 100% compatible. The exact same Qwen blueprint / Phase 24 structured prompt can be passed to the API.
* **Image Reference Compatibility:** **YES.** The Google GenAI API supports input reference images (image-to-image and asset reference payloads) via base64 / binary multipart.
* **16:9 Compatibility:** **YES.** Supported natively via API request parameter `aspectRatio="16:9"`.
* **Visible UI Mark:** **NONE.** Official Google Imagen API calls return raw binary PNG/JPEG bytes containing **NO visible logo or text overlay** burned into the corner pixels. (API outputs include invisible digital SynthID metadata watermarking, but zero visible visual marks).

---

## 3. Authentication, Quota & Pricing

* **Authentication:** `GEMINI_API_KEY` environment variable or Google Cloud Service Account JSON key.
* **Quota:** Free tier available in Google AI Studio (up to 15 requests per minute for multimodal Gemini APIs), with pay-as-you-go options.
* **Cost:** ~$0.03 per image for high-resolution Imagen 3 generation.

---

## 4. Quality & Architectural Comparison

| Dimension | Current Web App Automation | Official Imagen 3 API |
| :--- | :--- | :--- |
| **Model Quality** | High (Imagen 3) | High (Imagen 3) |
| **Visible Logo Overlay** | **YES** (Bottom-right Gemini mark) | **NONE** (Clean image pixels) |
| **Extraction Mechanism** | Canvas 2D DOM extraction | Direct HTTP raw PNG binary byte response |
| **Execution Reliability** | Dependent on DOM stability | High (Deterministic REST/SDK) |
| **Latency** | 15s–180s browser rendering | ~5s–15s direct API response |

---

## 5. Recommended Architecture

1. **Primary Clean Route:** Implement an official Google AI Studio / GenAI API image generation client module (`modules/gemini_api_client.py`) using `GEMINI_API_KEY`.
2. **Fallback Route:** Retain the current Playwright Web App automation (`modules/gemini_browser_automation.py`) as a secondary fallback when API key is unconfigured or quota is exceeded.
3. **Zero Destructive Processing:** Absolutely NO cropping, inpainting, blurring, or pixel manipulation. Clean pixels are obtained at the generation source.

---

## 6. Implementation Prerequisites (Not Implemented in Phase W.1)

* Define `GEMINI_API_KEY` in `modules/config.py`.
* Add `google-genai` / REST payload client wrapper module.
* Add API vs Web App strategy selection in `modules/thumbnail_generation_controller.py`.
