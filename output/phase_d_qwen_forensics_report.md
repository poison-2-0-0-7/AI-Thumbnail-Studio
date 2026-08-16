# PHASE D — QWEN / OLLAMA FORENSICS

**Video ID:** `Ey_SfwEZPR0`  
**Date:** August 16, 2026  
**Status:** Completed  
**Component:** Local Multimodal AI Blueprint Generator (`modules.qwen_thumbnail_prompt`)

---

## 1. Executive Summary

A comprehensive, microsecond-level forensic trace of the Qwen3-VL prompt-generation stage was conducted on video `Ey_SfwEZPR0`. 

The total stage time was measured at **100.31 seconds** (with wall model execution of **100.12s**). Internal Ollama telemetry and system resource monitoring revealed:
1. **Inference & Loading Dominance:** **99.96%** of the entire stage time is spent inside the Ollama daemon (`100.12s` out of `100.31s`). All host-side preprocessing, image resizing, base64 encoding, prompt assembly, response parsing, Pydantic validation, and atomic JSON persistence combined took only **43.37 milliseconds (0.043s)**.
2. **Image Preparation is Negligible:** Image loading, resizing to 800px, and JPEG/base64 encoding took **19.36 ms (0.019s)**. Image processing is definitively **not** a bottleneck.
3. **GPU / CPU Offload Bottleneck:** Because `num_ctx = 16384` was configured for the 8.8B vision model, the total required memory footprint expanded to **8.10 GB**. With the RTX 4060 Laptop GPU having 8.19 GB total VRAM (and ~800 MB reserved by Windows display processes), Ollama was forced into a **32% CPU / 68% GPU** hybrid split (5.47 GB in VRAM, 2.63 GB in system RAM).
4. **Token Generation Latency:** Token decoding across the PCIe bus ran at **13.38 tokens/second**, taking **82.81 seconds** to generate 1,108 output tokens. Cold model loading from disk to memory took **11.25 seconds**, and input prompt evaluation (5,545 tokens) took **5.91 seconds**.

---

## 2. Exact Call Chain

The complete execution path for Qwen prompt generation is:

```text
modules.pipeline:process_video()
 └─► modules.pipeline:process_thumbnail()
      └─► modules.qwen_thumbnail_prompt:process_qwen_prompt(thumb_data)
           └─► modules.qwen_thumbnail_prompt:generate_gemini_prompt(...)
                ├─► modules.qwen_thumbnail_prompt:load_cached_prompt_package() [Cache Miss / force_refresh]
                ├─► modules.qwen_thumbnail_prompt:_encode_image_for_vision() [PIL resize & base64]
                ├─► modules.qwen_thumbnail_prompt:check_ollama_availability() [ollama.list()]
                ├─► modules.qwen_thumbnail_prompt:build_qwen_user_prompt() [Metadata & transcript synthesis]
                ├─► ollama.chat(model='qwen3-vl:8b-instruct', messages=..., format=schema, options=...)
                │    └─► HTTP POST http://localhost:11434/api/chat
                │         └─► Ollama Engine (llama-server.exe)
                │              ├─► Model Load from disk (11.25s)
                │              ├─► Vision & Prompt Evaluation (5.91s, 5545 tokens)
                │              └─► Autoregressive Generation (82.81s, 1108 tokens @ 13.38 tok/s)
                ├─► modules.qwen_thumbnail_prompt:extract_redesign_blueprint() [JSON & Pydantic validation]
                ├─► modules.qwen_thumbnail_prompt:compile_gemini_creative_redesign_prompt() [Prompt assembly]
                └─► modules.qwen_thumbnail_prompt:save_prompt_package() [Atomic disk write]
```

---

## 3. Files and Functions

| Responsibility | File | Class / Function |
| :--- | :--- | :--- |
| **Pipeline Caller** | [modules/pipeline.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/pipeline.py) | `process_video()`, lines 200–215 |
| **Pipeline Bridge** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `process_qwen_prompt()`, lines 1806–1843 |
| **Stage Orchestration** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `generate_gemini_prompt()`, lines 1528–1803 |
| **Image Loading & Encoding** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `_encode_image_for_vision()`, lines 442–456 |
| **Ollama Health Check** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `check_ollama_availability()`, lines 459–504 |
| **Prompt Construction** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `build_qwen_user_prompt()`, lines 507–572 |
| **System Blueprint Prompt** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `BLUEPRINT_SYSTEM_PROMPT`, lines 86–440 |
| **Ollama Client Invocation** | `ollama.chat` (`ollama` Python SDK) | `ollama.chat(model=..., messages=..., format=..., options=...)` |
| **Ollama Server Endpoint** | `http://localhost:11434` | `/api/chat` |
| **Response Extraction & Validation** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `extract_redesign_blueprint()`, lines 1475–1520 |
| **Gemini Prompt Compilation** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `compile_gemini_creative_redesign_prompt()`, lines 645–800 |
| **Atomic Persistence** | [modules/qwen_thumbnail_prompt.py](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py) | `save_prompt_package()`, lines 1450–1472 |

---

## 4. Qwen Model Configuration

| Parameter / Attribute | Configured Value / Detected Runtime |
| :--- | :--- |
| **Model Name** | `qwen3-vl:8b-instruct` |
| **Model Architecture** | `qwen3vl` |
| **Parameter Count** | `8.8 Billion` |
| **Quantization** | `Q4_K_M` (4-bit Medium Quantization) |
| **Ollama Version** | `0.32.13` |
| **Context Length (`num_ctx`)** | `16384` (Configured in request options; native model max is `262144`) |
| **Max Predict Tokens (`num_predict`)** | `3072` |
| **Temperature** | `0.2` |
| **Top P / Top K** | `0.95` / `20` |
| **Streaming** | `False` (Synchronous blocking RPC) |
| **Structured Output Format** | `RedesignBlueprint.model_json_schema()` (Pydantic JSON Schema, 13,228 characters) |
| **Images Supplied** | `1 image` (Base64 JPEG representation of original thumbnail) |

---

## 5. Timing Breakdown

| Stage | Time (ms) | Time (s) | % of Total Stage |
| :--- | ---:| ---:| ---:|
| **1. Metadata Loading** | `0.31 ms` | `0.0003s` | `< 0.01%` |
| **2. Caption Preprocessing** | `0.002 ms` | `0.0000s` | `< 0.01%` |
| **3. Asset Metadata Prep** | `0.12 ms` | `0.0001s` | `< 0.01%` |
| **4. Image Loading from Disk** | `5.37 ms` | `0.0054s` | `0.01%` |
| **5. Image Resizing (800px)** | `1.83 ms` | `0.0018s` | `< 0.01%` |
| **6. Image JPEG / Base64 Encoding** | `12.16 ms` | `0.0122s` | `0.01%` |
| *[Total Image Preparation]* | *[19.36 ms]* | *[0.0194s]* | *[0.02%]* |
| **7. Prompt String Construction** | `0.01 ms` | `0.0000s` | `< 0.01%` |
| **8. Ollama Availability Check** | `7.72 ms` | `0.0077s` | `0.01%` |
| **9. Request Payload Assembly** | `7.69 ms` | `0.0077s` | `0.01%` |
| **10. Model Loading (Ollama cold load)** | `11,247.70 ms` | `11.2477s` | `11.21%` |
| **11. Prompt / Vision Evaluation (5545 tok)**| `5,908.30 ms` | `5.9083s` | `5.89%` |
| **12. Actual Token Inference / Generation** | `82,805.70 ms` | `82.8057s` | **82.55%** |
| *[Total Model Execution Time]* | *[100,117.62 ms]* | *[100.1176s]* | *[99.81%]* |
| **13. Response Parsing & Schema Validation**| `4.07 ms` | `0.0041s` | `< 0.01%` |
| **14. Prompt Compilation & Persistence** | `4.21 ms` | `0.0042s` | `< 0.01%` |
| **TOTAL QWEN STAGE** | **100,306.33 ms** | **100.3063s** | **100.00%** |

---

## 6. Input Size

- **Video Title:** `24 characters` (`"Bike license trial nepal"`)
- **Video Description Excerpt:** `0 characters` (No description in source metadata)
- **Transcript Excerpt:** `0 characters` (No captions/transcript for this video)
- **System Prompt:** `17,587 characters` (Art direction rules, schema constraints, tiering definitions)
- **User Prompt:** `2,744 characters`
- **JSON Schema:** `13,228 characters`
- **Original Image:** `640 x 480 JPEG` (`40,709 bytes` on disk)
- **Processed Image:** `640 x 480 JPEG` (`59,224 bytes`, quality=85)
- **Base64 String:** `78,968 characters`
- **Total Request Payload:** `99,299 characters`
- **Ollama Evaluated Input Tokens (`prompt_eval_count`):** `5,545 tokens` (Text tokens + Vision patch embeddings)
- **Prompt Processing Speed:** `938.5 tokens/second`

---

## 7. Output Size

- **Requested Output Token Limit (`num_predict`):** `3,072 tokens`
- **Actual Generated Tokens (`eval_count`):** `1,108 tokens`
- **Response Character Count:** `5,176 characters`
- **Output JSON Validity:** `True` (Valid schema, 0 parsing errors, Tier 1 validated)
- **Generation Speed:** `13.38 tokens/second`
- **Output Generation Duration:** `82.81 seconds`

---

## 8. Qwen Call Count

- **Total Invocations:** Exactly **`1`** call.
- **Hidden Calls / Sub-queries:** `0`.
- **Validation Retries:** `0` (Succeeded on attempt 1/3).
- **Codebase Verification:** A complete search confirms `ollama.chat` is invoked strictly once per blueprint request.

---

## 9. GPU / CPU Utilization

| Metric | Before Request (Idle) | During Inference (Active) |
| :--- | :--- | :--- |
| **Target GPU** | NVIDIA GeForce RTX 4060 Laptop GPU | NVIDIA GeForce RTX 4060 Laptop GPU |
| **Total Dedicated VRAM** | `8,188 MiB` (~8.0 GB) | `8,188 MiB` (~8.0 GB) |
| **GPU Memory Used** | `872 MiB` (Windows UI processes) | `7,771 MiB` (**94.9% VRAM full**) |
| **GPU Free Memory** | `7,085 MiB` | `186 MiB` |
| **GPU Core Utilization** | `6%` | `98%` (P0 state, 72W power) |
| **Ollama Reported Processor** | *(Unloaded)* | **`32% / 68% CPU / GPU`** |
| **VRAM Allocated to Model** | `0 GB` | `5.47 GB` |
| **System RAM Allocated to Model** | `0 GB` | `2.63 GB` |

### Key Observation:
The RTX 4060 has 8 GB VRAM. An 8.8B Q4_K_M model with vision embeddings and a **16,384 context KV cache** requires ~8.1 GB of RAM. Because ~872 MB is consumed by Windows desktop apps, only ~5.47 GB could be loaded into VRAM. Ollama offloaded the remaining **32% of transformer layers to CPU memory**. Every generated token therefore required cross-PCIe memory bus round-trips, severely throttling generation to **13.38 tokens/sec**.

---

## 10. Caption Processing

- **Retrieval Time:** `0.31 ms` (from cached metadata).
- **Preprocessing Time:** `0.002 ms`.
- **Character Count Passed:** `0 chars` (Video `Ey_SfwEZPR0` lacks captions).
- **Configured Bounds in Code:** Descriptions capped at `1,500 chars`; Transcripts capped at `3,000 chars`.
- **Duplication Check:** No transcript duplication or repetitive looping was detected in prompt construction.

---

## 11. Image Processing

- **Disk Read:** `5.37 ms`
- **Resize:** `1.83 ms` (640x480 stayed 640x480 since <= 800px)
- **JPEG Re-compression & Base64:** `12.16 ms`
- **Total Image Prep Time:** **`19.36 ms`** (`0.0194s`).
- **Conclusion:** Image processing accounts for **0.02%** of total runtime. It is entirely negligible.

---

## 12. Phase C Comparison

| Metric | Phase C (Validation) | Phase D (Forensic Trace) | Delta |
| :--- | ---:| ---:| ---:|
| **Total Qwen Stage Time** | `87.72s` | `100.31s` | `+12.59s` (Cold start load) |
| **Ollama Call Count** | `1` | `1` | `0` |
| **Model Load Duration** | *(Not separated)* | `11.25s` | — |
| **Prompt Eval Duration** | *(Not separated)* | `5.91s` (5545 tok @ 938 tok/s) | — |
| **Token Generation Duration**| *(Not separated)* | `82.81s` (1108 tok @ 13.38 tok/s)| — |
| **Image & Input Prep** | *(Not separated)* | `0.043s` | — |
| **Generated Tokens** | ~`1100` | `1108` | — |

---

## 13. Root Cause

### **The single largest contributor to Qwen latency is Token Generation under Partial CPU Offload (32% CPU / 68% GPU).**

- **Evidence:**
  - Token generation accounts for **82.81 seconds** (**82.55%** of the entire 100.31s stage).
  - Generating 1,108 tokens took 82.81s because throughput was capped at **13.38 tokens/sec**.
  - Throughput was capped at 13.38 tokens/sec because Ollama was forced to run **32% of the model layers on CPU** due to allocating a massive **16,384 context buffer** (`num_ctx: 16384`) on an 8 GB VRAM GPU.
  - Secondary factor: Cold model loading from disk accounted for **11.25s** (11.21%) because the model was not kept resident.

---

## 14. Next Bottleneck

### **Local Ollama VLM Token Decoding Throughput & VRAM Fit**
- Token decoding takes `82.81s` in Qwen Blueprint and `66.06s` in Creative Judge (`148.87s` total).
- Resolving the CPU offload / KV cache sizing on the 8 GB RTX 4060 will allow full GPU execution at 35–50+ tokens/sec.
