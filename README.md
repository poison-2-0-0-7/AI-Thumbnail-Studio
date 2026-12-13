# AI Thumbnail Studio

AI Thumbnail Studio is an automated YouTube thumbnail analysis, redesign, and creator outreach pipeline.

---

## Control Center setup on Windows

From a fresh clone, use Python 3.10 or later. The full desktop workflow also requires Google Chrome.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m playwright install chromium
```

Launch the desktop app with `Launch_TAI.bat`. Configure the required accounts in the Control Center. A fresh installation starts without authenticated browser profiles or Titan credentials.

To check the dashboard and queue without starting a pipeline run, launch the local server directly.

```powershell
$env:TAI_STOP_BEFORE_OUTREACH = "1"
.\.venv\Scripts\python.exe -m modules.control_center.server 8765
```

Open [the local Control Center](http://127.0.0.1:8765/). The dashboard should load and report that accounts need setup. Stop the server with Ctrl+C when finished.

---

## 1. Project Overview

The system processes YouTube creator leads from CSV input, extracts video metadata and transcripts, downloads original thumbnail images, and uses a local multimodal AI model (**Qwen3-VL 8B Instruct** via Ollama) to analyze the thumbnail and generate production-ready **Gemini image-editing prompts**.

```
┌─────────────────────────────────────────────────────────────┐
│  PRODUCTION PIPELINE (M1 → M2 → M3 → Qwen3-VL)              │
│                                                             │
│  CSV                                                        │
│   ↓                                                         │
│  M1: CSV Reader (modules/csv_reader.py)                     │
│   ↓                                                         │
│  M2: YouTube Metadata & Transcript (youtube_metadata.py)    │
│   ↓                                                         │
│  M3: Thumbnail Downloader (thumbnail_downloader.py)         │
│   ↓                                                         │
│  Qwen3-VL 8B Instruct via Ollama (qwen_thumbnail_prompt.py) │
│   ↓                                                         │
│  Gemini-ready Thumbnail Redesign Prompt                     │
│   ↓                                                         │
│  Atomic Prompt Package Storage (data/prompt_packages/)      │
└─────────────────────────────────────────────────────────────┘
```

---

## 2. Implemented Modules

### Module 1: CSV Reader ([`modules/csv_reader.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/csv_reader.py))
- Reads and validates creator lead CSV files (`email`, `video_url`).
- Enforces RFC-compliant email validation and YouTube URL parsing.
- Employs atomic file-locking (`portalocker`) for safe concurrent multi-process execution.

### Module 2: YouTube Metadata Extractor ([`modules/youtube_metadata.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/youtube_metadata.py))
- Extracts video metadata (title, uploader, channel, duration, view count, tags, categories) via `yt-dlp`.
- Retrieves video transcripts and subtitles via `youtube-transcript-api`.
- Implements exponential back-off retry logic (`tenacity`) and disk caching (`data/metadata/`).

### Module 3: Thumbnail Downloader ([`modules/thumbnail_downloader.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/thumbnail_downloader.py))
- Downloads maximum-resolution static thumbnails from YouTube CDN edge endpoints.
- Verifies image integrity and formats via `Pillow` (JPEG, PNG, WEBP).
- Caches thumbnails in `data/thumbnails/{video_id}.jpg`.

### Qwen3-VL Multimodal Stage ([`modules/qwen_thumbnail_prompt.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/qwen_thumbnail_prompt.py))
- Uses local `qwen3-vl:8b-instruct` via Ollama.
- Acts as visual analyst, YouTube art director, redesign strategist, and Gemini prompt engineer.
- Uses proven V4 director philosophy: preserves real subjects/story, redesigns presentation aggressively for 16:9, mobile readability, strong typography, and photorealism.
- Saves prompt packages to `data/prompt_packages/{video_id}.json`.

---

## 3. CLI Usage

```bash
# Run the complete production pipeline across all creators
python main.py run

# Process a specific video ID
python main.py run --video-id Ey_SfwEZPR0

# Force regeneration bypassing cache
python main.py run --video-id Ey_SfwEZPR0 --force

# Dry run mode
python main.py run --dry-run

# Run system diagnostic / health check (checks Python, CSV, and Ollama)
python main.py doctor

# Check pipeline status
python main.py status
```

---

## 4. Repository Structure

```
AI Thumbnail Studio/
 ├── modules/
 │    ├── config.py                 # Centralized configuration & constants
 │    ├── models.py                 # Core Pydantic data models
 │    ├── csv_reader.py             # Module 1: CSV Reader
 │    ├── youtube_metadata.py       # Module 2: YouTube Metadata Extractor
 │    ├── thumbnail_downloader.py   # Module 3: Thumbnail Downloader
 │    ├── qwen_thumbnail_prompt.py  # Qwen3-VL Multimodal Prompt Director
 │    ├── pipeline.py               # Production pipeline orchestrator
 │    └── cli.py                    # TAI Command-Line Interface
 ├── tests/
 │    ├── test_csv_reader.py
 │    ├── test_youtube_metadata.py
 │    ├── test_thumbnail_downloader.py
 │    ├── test_qwen_thumbnail_prompt.py
 │    └── test_pipeline.py
 ├── data/
 │    ├── creators.csv              # Input lead CSV data
 │    ├── metadata/                 # Cached video metadata JSON
 │    ├── thumbnails/               # Downloaded source thumbnails
 │    └── prompt_packages/          # Generated Gemini prompt packages
 ├── logs/                          # Runtime log directory
 ├── main.py                        # CLI entry point
 ├── requirements.txt               # Dependencies
 ├── pytest.ini                     # Pytest configuration
 ├── pyproject.toml                 # Package metadata
 └── setup.py                       # Package setup script
```
