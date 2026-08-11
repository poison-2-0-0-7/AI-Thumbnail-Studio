# AI Thumbnail Studio

AI Thumbnail Studio is an automated YouTube thumbnail analysis, redesign, and creator outreach pipeline.

---

## 1. Project Overview

The system automates creator lead processing from CSV input, extracts YouTube video metadata and captions, retrieves source thumbnails, and will provide intelligent redesign recommendations and generated thumbnail alternatives for outreach campaigns.

```
┌─────────────────────────────────────────────────────────────┐
│  CURRENT IMPLEMENTED FOUNDATION                             │
│  Module 1: CSV Reader                                       │
│  Module 2: YouTube Metadata & Captions Extractor            │
│  Module 3: YouTube Thumbnail Downloader                     │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│  UPCOMING ARCHITECTURE (NEXT-GENERATION PIPELINE)           │
│  Module 4: Thumbnail Understanding (Multi-modal inspection) │
│  Module 5: Redesign Strategy (Strategic decision matrix)     │
│  Module 6: Gemini Image Prompt Compiler                     │
│  Module 7: Gemini App Automation (Image generation/editing) │
│  Module 8: Generation Verification (Quality & safety QA)    │
│  Module 9: Before/After Visual Composition                  │
│  Module 10: Outreach Email Copywriter                       │
│  Module 11: Gmail Drafts & Pipeline Orchestration           │
└─────────────────────────────────────────────────────────────┘
```

---

## 2. Current Verified Foundation (Modules 1–3)

The repository currently contains the verified, production-ready foundation modules:

### Module 1: CSV Reader ([`modules/csv_reader.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/csv_reader.py))
- Reads and validates creator lead CSV files (`email`, `video_url`).
- Enforces strict RFC-compliant email validation and canonical YouTube URL parsing.
- Employs atomic file-locking (`portalocker`) for safe concurrent multi-process execution.
- Covered by 49 comprehensive unit tests in [`tests/test_csv_reader.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/tests/test_csv_reader.py).

### Module 2: YouTube Metadata Extractor ([`modules/youtube_metadata.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/youtube_metadata.py))
- Extracts complete video metadata (title, uploader, channel, duration, view count, tags, categories) via `yt-dlp`.
- Retrieves video transcripts and subtitles via `youtube-transcript-api`.
- Implements exponential back-off retry logic (`tenacity`) and atomic disk caching.
- Covered by 93 unit and mock tests in [`tests/test_youtube_metadata.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/tests/test_youtube_metadata.py).

### Module 3: Thumbnail Downloader ([`modules/thumbnail_downloader.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/thumbnail_downloader.py))
- Downloads maximum-resolution static thumbnails from YouTube CDN edge endpoints.
- Verifies image integrity and formats via `Pillow` (JPEG, PNG, WEBP).
- Handles transient network dropouts with exponential retries and permanent 404/403 classification.
- Covered by 65 unit and network tests in [`tests/test_thumbnail_downloader.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/tests/test_thumbnail_downloader.py).

---

## 3. Next-Generation Direction (Modules 4+)

The project is pivoting away from complex local image generation stacks (ComfyUI / Stable Diffusion / Flux) in favor of a streamlined architecture leveraging **Gemini App image generation and editing** through user subscription workflows.

### Target Roadmap (To Be Designed):
1. **Module 4 (Thumbnail Understanding)**: Multi-modal visual inspection, subject detection, OCR, and composition diagnosis.
2. **Module 5 (Redesign Strategy)**: Strategic redesign planner establishing color targets, subject placement, and safe zones.
3. **Module 6 (Gemini Image Prompt)**: Compiler translating redesign specifications into precise image-generation instructions.
4. **Module 7 (Gemini App Automation)**: Image synthesis and localized editing via the Gemini App interface.
5. **Module 8 (Generation Verification)**: Quality assurance validating text safe zones, subject fidelity, and composition balance.
6. **Module 9 (Before/After Composition)**: Side-by-side comparison asset builder for outreach presentations.
7. **Module 10 (Outreach Email Copywriter)**: Contextual, high-converting outreach email generator.
8. **Module 11 (Gmail Drafts & Orchestration)**: Automated Gmail draft assembly and batch pipeline runner.

> **Note on Implementation Status**: Modules 4–11 and Gemini App automation are upcoming architectural goals; they are intentionally not yet implemented in this repository foundation.

---

## 4. Repository Structure

```
AI Thumbnail Studio/
 ├── modules/
 │    ├── config.py                 # Centralized configuration for Modules 1-3
 │    ├── models.py                 # Core Pydantic models (VideoMetadata, ThumbnailData)
 │    ├── csv_reader.py             # Module 1: CSV Reader
 │    ├── youtube_metadata.py       # Module 2: YouTube Metadata Extractor
 │    └── thumbnail_downloader.py   # Module 3: Thumbnail Downloader
 ├── tests/
 │    ├── test_csv_reader.py        # 49 tests for Module 1
 │    ├── test_youtube_metadata.py  # 93 tests for Module 2
 │    └── test_thumbnail_downloader.py # 65 tests for Module 3
 ├── data/
 │    └── creators.csv              # Input lead CSV data
 ├── logs/                          # Runtime log directory
 ├── docs/                          # Architecture documentation
 ├── requirements.txt               # Minimal Python dependencies for Modules 1-3
 ├── pytest.ini                     # Test suite configuration
 ├── pyproject.toml                 # Package metadata
 ├── setup.py                       # Package setup script
 └── README.md                      # Project documentation
```

---

## 5. Getting Started & Testing

### Installation
```bash
pip install -r requirements.txt
```

### Running Tests
Execute the complete test suite (207 tests):
```bash
python -m pytest -q
```
