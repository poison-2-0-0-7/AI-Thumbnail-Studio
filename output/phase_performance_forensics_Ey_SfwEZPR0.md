# SINGLE VIDEO PERFORMANCE FORENSICS

**Video:** `Ey_SfwEZPR0`
**Total Runtime:** `1103.15 seconds` (18.39 minutes)
**Start Time (UTC):** `2026-08-16T07:30:01.377140+00:00`
**End Time (UTC):** `2026-08-16T07:48:25.306604+00:00`

## TOP 10 BOTTLENECKS

| Rank | Stage | Duration (s) | % Total |
|:---:|:---|:---:|:---:|
| 1 | Gemini Single Attempt Execution | 920.17s | 83.4% |
| 2 | 16, 17, 18. Gemini Image Generation, Detection & Download | 746.05s | 67.6% |
| 3 | Gemini Asset & Source Upload | 88.46s | 8.0% |
| 4 | 8 & 9. Qwen Prompt & Creative Brief Generation | 88.25s | 8.0% |
| 5 | Qwen/Ollama Call #1 (generate_gemini_prompt) | 88.01s | 8.0% |
| 6 | Qwen/Ollama Call #2 (evaluate_thumbnail_creative_quality) | 53.13s | 4.8% |
| 7 | 19. Gemini Thread Cleanup | 32.54s | 3.0% |
| 8 | 15. Gemini Prompt Insertion & Submission | 29.02s | 2.6% |
| 9 | 6. Asset Extraction (Full Execution) | 28.29s | 2.6% |
| 10 | YOLO Object Detection Inference | 18.96s | 1.7% |

## COMPLETE TIMELINE

| Elapsed (s) | Stage Name | Duration (s) | Status |
|:---|:---|:---:|:---:|
| `N/A` | 1. CSV loading | — | `NOT_EXECUTED` |
| `000.08s` | 2. Video metadata loading | 0.00s | `EXECUTED` |
| `N/A` | 3. YouTube metadata extraction | — | `NOT_EXECUTED` |
| `N/A` | 4. Caption/transcript retrieval | — | `NOT_EXECUTED` |
| `N/A` | 5. Original thumbnail download/loading | — | `NOT_EXECUTED` |
| `088.39s` | 6. Asset extraction | 28.29s | `EXECUTED` |
| `N/A` | 7. Asset manifest loading | — | `NOT_EXECUTED` |
| `000.14s` | 8. Qwen visual analysis | 88.25s | `EXECUTED` |
| `000.14s` | 9. Qwen prompt/creative brief generation | 88.25s | `EXECUTED` |
| `N/A` | 10. Pre-Gemini composition | — | `NOT_EXECUTED` |
| `N/A` | 11. Gemini account selection | — | `NOT_EXECUTED` |
| `116.78s` | 12. Gemini browser startup | 920.17s | `EXECUTED` |
| `N/A` | 13. Gemini navigation | — | `NOT_EXECUTED` |
| `127.96s` | 14. Gemini thread creation | 0.28s | `EXECUTED` |
| `160.09s` | 15. Gemini prompt insertion | 29.02s | `EXECUTED` |
| `169.70s` | 16. Gemini image generation | 746.05s | `EXECUTED` |
| `169.70s` | 17. Gemini artifact detection | 746.05s | `EXECUTED` |
| `169.70s` | 18. Gemini download | 746.05s | `EXECUTED` |
| `1007.16s` | 19. Gemini thread cleanup | 32.54s | `EXECUTED` |
| `411.98s` | 20. Browser resource cleanup | 0.90s | `EXECUTED` |
| `N/A` | 21. Technical QA | — | `NOT_EXECUTED` |
| `N/A` | 22. Creative QA | — | `NOT_EXECUTED` |
| `1103.13s` | 23. Final persistence/reporting | 0.00s | `EXECUTED` |

## QWEN FORENSICS

**Qwen Call Count:** `2`
**Total Qwen Prompt Generation Duration:** `88.25s`
**Total Ollama Inference Wall Time (All Calls):** `141.27s`

### Detailed Qwen/Ollama Calls

#### Call #1: qwen_thumbnail_prompt.py:generate_gemini_prompt
- **Model:** `qwen3-vl:8b-instruct`
- **Duration:** `88.14s` (Wall clock: 2026-08-16T07:30:02.396525+00:00 → 2026-08-16T07:31:30.531778+00:00)
- **Input:** 1 image(s), 17587 system chars, 2744 user chars
- **Output:** 4784 response chars (1026 tokens)
- **Hardware Timings:**
  - Model Load (`load_duration`): `8491.19 ms`
  - Prompt Eval (`prompt_eval_duration`): `5566.33 ms` (5545 prompt tokens)
  - Token Generation (`eval_duration`): `73763.37 ms` (1026 completion tokens)

#### Call #2: thumbnail_creative_judge.py:evaluate_thumbnail_creative_quality
- **Model:** `qwen3-vl:8b-instruct`
- **Duration:** `53.13s` (Wall clock: 2026-08-16T07:47:32.148951+00:00 → 2026-08-16T07:48:25.281029+00:00)
- **Input:** 2 image(s), 10109 system chars, 1560 user chars
- **Output:** 4383 response chars (965 tokens)
- **Hardware Timings:**
  - Model Load (`load_duration`): `7807.26 ms`
  - Prompt Eval (`prompt_eval_duration`): `5028.15 ms` (4827 prompt tokens)
  - Token Generation (`eval_duration`): `40179.82 ms` (965 completion tokens)

### Qwen Internal Sub-Stage Breakdown (A–AC)

| Operation | Duration (s) | Status |
|:---|:---:|:---:|
| A. Qwen module initialization | 0.0000s | `NOT_EXECUTED` |
| B. Ollama/process initialization | 0.3780s | `EXECUTED` |
| C. Model availability check | 0.0105s | `EXECUTED` |
| D. Model loading/warm-up | 0.0000s | `NOT_EXECUTED` |
| E. Input thumbnail loading | 0.0000s | `NOT_EXECUTED` |
| F. Image preprocessing | 0.0000s | `NOT_EXECUTED` |
| G. Qwen Image Encoding / Base64 Conversion | 0.0734s | `EXECUTED` |
| H. Transcript/caption loading | 0.0000s | `NOT_EXECUTED` |
| I. Transcript preprocessing | 0.0000s | `NOT_EXECUTED` |
| J. Metadata preparation | 0.0000s | `NOT_EXECUTED` |
| K. Asset manifest loading | 0.0000s | `NOT_EXECUTED` |
| L. Asset metadata preparation | 0.0000s | `NOT_EXECUTED` |
| M. Previous analysis loading | 0.0000s | `NOT_EXECUTED` |
| N. Qwen system prompt construction | 0.0000s | `NOT_EXECUTED` |
| O. Qwen user prompt construction | 0.0000s | `EXECUTED` |
| P. Context assembly | 0.0000s | `NOT_EXECUTED` |
| Q. Qwen/Ollama request submission | 141.1436s | `EXECUTED` |
| R. Time waiting for Qwen response | 0.0000s | `NOT_EXECUTED` |
| S. Qwen inference time (Hardware Evaluated) | 26.4215s | `EXECUTED` |
| T. Qwen response parsing | 0.0056s | `EXECUTED` |
| U. JSON/schema validation | 0.0056s | `EXECUTED` |
| V. Pydantic validation | 0.0056s | `EXECUTED` |
| W. Retry/backoff | 0.0000s | `NOT_EXECUTED` |
| X. Any second Qwen call | 53.1288s | `EXECUTED` |
| Y. Creative brief generation | 0.0000s | `NOT_EXECUTED` |
| Z. Final Gemini prompt compilation | 0.0000s | `EXECUTED` |
| AA. Prompt package serialization | 0.0000s | `NOT_EXECUTED` |
| AB. Prompt package file write | 0.0065s | `EXECUTED` |
| AC. Any additional Qwen call hidden inside another module | 53.1288s | `EXECUTED` |

## GEMINI FORENSICS

**Gemini Total Wall Time:** `920.17s`

| Gemini Stage | Duration (s) |
|:---|:---:|
| Profile Lock Release & Zombie Cleanup | 0.07s |
| Gemini Single Attempt Execution | 295.59s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Browser Window Minimize | 0.02s |
| Browser Window Minimize | 0.01s |
| 14. Gemini Thread Creation & Auth Check | 0.10s |
| Gemini Asset & Source Upload | 32.03s |
| 15. Gemini Prompt Insertion & Submission | 9.61s |
| 16, 17, 18. Gemini Image Generation, Detection & Download | 240.43s |
| Gemini Session Reset | 0.38s |
| 20. Browser Resource Cleanup | 0.38s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Gemini Single Attempt Execution | 290.91s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Browser Window Minimize | 0.02s |
| Browser Window Minimize | 0.01s |
| 14. Gemini Thread Creation & Auth Check | 0.09s |
| Gemini Asset & Source Upload | 32.64s |
| 15. Gemini Prompt Insertion & Submission | 9.62s |
| 16, 17, 18. Gemini Image Generation, Detection & Download | 242.65s |
| Gemini Session Reset | 0.25s |
| 20. Browser Resource Cleanup | 0.25s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Gemini Single Attempt Execution | 333.67s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Browser Window Minimize | 0.02s |
| Browser Window Minimize | 0.01s |
| 14. Gemini Thread Creation & Auth Check | 0.09s |
| Gemini Asset & Source Upload | 23.78s |
| 15. Gemini Prompt Insertion & Submission | 9.78s |
| 16, 17, 18. Gemini Image Generation, Detection & Download | 262.97s |
| Gemini Download Image Validation | 0.01s |
| 19. Gemini Thread Cleanup | 32.54s |
| Gemini Session Reset | 0.27s |
| 20. Browser Resource Cleanup | 0.27s |
| Profile Lock Release & Zombie Cleanup | 0.01s |
| Profile Lock Release & Zombie Cleanup | 0.01s |

## ASSET EXTRACTION

**Asset Extraction Total Duration:** `28.29s`

| Asset Operation | Duration (s) |
|:---|:---:|
| YOLO Object Detection Inference | 18.96s |
| YOLO Model Initialization/Loading | 11.50s |
| InsightFace Face Detection Inference | 7.46s |
| InsightFace Model Initialization/Loading | 1.14s |
| Orange Cones Color Detection | 0.01s |
| Yellow Markings Color Detection | 0.00s |
| GrabCut Foreground Segmentation | 0.59s |
| Source Region Cropping & Image Resizing | 0.00s |
| Source Region Cropping & Image Resizing | 0.00s |
| Source Region Cropping & Image Resizing | 0.00s |
| Source Region Cropping & Image Resizing | 0.00s |
| GrabCut Foreground Segmentation | 0.35s |
| Interaction Hero Segmentation | 0.71s |
| Asset Debug Visualization Generation | 0.04s |
| Asset Manifest File Write | 0.00s |
| YOLO Model Initialization/Loading | 0.00s |

## CREATIVE QA

**Creative QA Total Duration:** `0.00s`

| Creative QA Operation | Duration (s) |
|:---|:---:|
| Creative QA Image Encoding | 0.00s |
| Creative QA Image Encoding | 0.05s |
| Creative QA User Prompt Construction | 0.00s |
| Creative QA Response Parsing & Schema Validation | 0.00s |

## TECHNICAL QA

**Technical QA Total Duration:** `0.00s`

| Technical QA Check | Duration (s) |
|:---|:---:|
| Technical Image Dimensions & File Validation | 0.05s |
| QA Candidate YOLO & Face Detections | 9.02s |
| EasyOCR Model Initialization/Loading | 2.51s |
| QA Tier 1 & Tier 2 Asset Verification | 0.18s |
| QA Source Asset Perceptual Fidelity | 0.05s |
| QA Source Asset Perceptual Fidelity | 0.00s |
| QA Source Asset Perceptual Fidelity | 0.00s |
| QA Typography & OCR Evaluation | 0.00s |
| QA Composition & Layout Evaluation | 0.00s |
| QA Hallucination Risk Evaluation | 0.00s |
| QA Visualization Image Generation | 0.08s |

## WAIT / SLEEP TIME

**Total Explicit Sleep / Fixed Delays:** `754.02s`

| Location | Call Count | Total Sleep (s) |
|:---|:---:|:---:|
| `gemini_browser_automation.py:_run_gemini_generation_attempt:1044` | 3 | 0.90s |
| `gemini_browser_automation.py:_run_gemini_generation_attempt:1055` | 3 | 9.00s |
| `gemini_browser_automation.py:upload_source_and_assets:411` | 9 | 9.01s |
| `gemini_browser_automation.py:upload_source_and_assets:448` | 3 | 9.00s |
| `gemini_browser_automation.py:insert_prompt_and_submit:496` | 3 | 1.50s |
| `gemini_browser_automation.py:insert_prompt_and_submit:500` | 3 | 3.00s |
| `gemini_browser_automation.py:insert_prompt_and_submit:521` | 3 | 9.00s |
| `gemini_browser_automation.py:wait_for_generation_and_extract_image:542` | 3 | 15.00s |
| `gemini_browser_automation.py:wait_for_generation_and_extract_image:599` | 231 | 693.10s |
| `gemini_browser_automation.py:generate_thumbnail_via_gemini_web:1261` | 1 | 3.00s |
| `gemini_browser_automation.py:wait_for_generation_and_extract_image:609` | 1 | 1.00s |
| `gemini_browser_automation.py:cleanup_gemini_thread_ui:803` | 1 | 0.50s |

## DUPLICATE WORK

| Operation | Count | Total Duration (s) | Wasted Overhead (s) |
|:---|:---:|:---:|:---:|
| Ollama List/Availability Check | 2 | 0.38s | 0.37s |
| YOLO Model Initialization/Loading | 2 | 11.50s | 0.00s |
| GrabCut Foreground Segmentation | 2 | 0.95s | 0.35s |
| Source Region Cropping & Image Resizing | 4 | 0.00s | 0.00s |
| Profile Lock Release & Zombie Cleanup | 10 | 0.17s | 0.10s |
| Gemini Single Attempt Execution | 3 | 920.17s | 624.58s |
| Browser Window Minimize | 6 | 0.09s | 0.07s |
| 14. Gemini Thread Creation & Auth Check | 3 | 0.28s | 0.18s |
| Gemini Asset & Source Upload | 3 | 88.46s | 56.42s |
| 15. Gemini Prompt Insertion & Submission | 3 | 29.02s | 19.40s |
| 16, 17, 18. Gemini Image Generation, Detection & Download | 3 | 746.05s | 505.62s |
| Gemini Session Reset | 3 | 0.90s | 0.52s |
| 20. Browser Resource Cleanup | 3 | 0.90s | 0.52s |
| QA Source Asset Perceptual Fidelity | 3 | 0.06s | 0.01s |
| Creative QA Image Encoding | 2 | 0.06s | 0.05s |

## ROOT CAUSE

Based on the forensic evidence collected during the live execution of video `Ey_SfwEZPR0`:

1. **Single Largest Bottleneck:** `Gemini Single Attempt Execution` taking `920.17s` (83.4% of total runtime).
2. **Qwen Prompt Generation Breakdown:** Took `88.25s`. The inference itself took `88.14s`.
3. **Gemini Web Automation Breakdown:** Took `920.17s` across browser launch, page navigation, asset uploads, image generation wait, and download.
4. **Creative Judge QA Breakdown:** Took `0.00s` evaluating candidate quality with Qwen3-VL vision.
5. **Asset Extraction & Technical QA:** Asset extraction took `28.29s` and Technical QA took `0.00s`.
6. **Sleeps & Polling Delays:** Cumulative `time.sleep()` calls throughout the pipeline accounted for `754.02s`.

## FINAL CONCLUSION

Explicit answers to forensic questions:

1. **Why does one video currently take the measured runtime?**  
   The cumulative runtime of 1103.15s is distributed across: Gemini browser automation (920.17s), Qwen prompt generation (88.25s), Creative Judge QA (0.00s), Asset extraction (28.29s), Technical QA (0.00s), and explicit sleep/polling waits (754.02s).

2. **What is the single largest bottleneck?**  
   `Gemini Single Attempt Execution` (920.17s).

3. **How many seconds does Qwen prompt generation actually take?**  
   `88.25s` total.

4. **How many Qwen calls happen?**  
   `2` Qwen calls.
   - Call #1: `qwen_thumbnail_prompt.py:generate_gemini_prompt` — `88.14s`
   - Call #2: `thumbnail_creative_judge.py:evaluate_thumbnail_creative_quality` — `53.13s`

5. **Why does Qwen take longer now than the earlier <30 second behavior?**  
   Inference prompt length is now `2744` chars (large schema + context + vision encoding). Generating a deep structured JSON blueprint (1026 tokens) on an 8B vision model at temperature 0.2 takes 88.14s.

6. **Is Qwen model loading happening repeatedly?**  
   Model load duration on Call #1 was `8491.19 ms`. Ollama kept the model hot in VRAM.

7. **Is Ollama restarting?**  
   NO. Ollama daemon remained running throughout the pipeline.

8. **Are there hidden retries?**  
   Total Qwen calls = 2. Retries detected: 0.

9. **Is duplicate work occurring?**  
   YES.

10. **How much time is spent waiting rather than computing?**  
    Explicit fixed waits (`time.sleep`): `754.02s`.

11. **How much time is Gemini itself taking?**  
    `920.17s`.

12. **How much time is Creative QA taking?**  
    `0.00s`.

13. **How much time is asset extraction taking?**  
    `28.29s`.
