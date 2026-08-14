"""
config.py
=========

Centralized configuration for the AI Thumbnail Studio pipeline.

Holds constants and path configurations shared across:
- Module 1: CSV Reader
- Module 2: YouTube Metadata Extractor
- Module 3: Thumbnail Downloader
- Qwen Multimodal AI Stage: Qwen3-VL 8B Instruct (Ollama)
- Gemini Web App Browser Automation

This module has zero internal dependencies on other project modules.
"""

from __future__ import annotations

import os
from pathlib import Path


# ---------------------------------------------------------------------------
# Filesystem layout
# ---------------------------------------------------------------------------

#: Root of the project. config.py lives in <root>/modules/, so the parent of
#: the parent directory is the project root.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

#: Default location of the creators CSV file.
DEFAULT_CSV_PATH: Path = PROJECT_ROOT / "data" / "creators.csv"

#: Directory where log files are written.
LOG_DIR: Path = PROJECT_ROOT / "logs"

#: Log file used by Module 1 (CSV Reader).
MODULE1_LOG_PATH: Path = LOG_DIR / "module1.log"

#: Log file used by Module 2 (YouTube Metadata Extractor).
MODULE2_LOG_PATH: Path = LOG_DIR / "module2.log"

#: Log file used by Module 3 (Thumbnail Downloader).
MODULE3_LOG_PATH: Path = LOG_DIR / "module3.log"

#: Log file used by Qwen Multimodal AI Stage.
QWEN_LOG_PATH: Path = LOG_DIR / "qwen_prompt.log"

#: Log file used by Gemini Web App Browser Automation.
GEMINI_AUTOMATION_LOG_PATH: Path = LOG_DIR / "gemini_browser.log"


# ---------------------------------------------------------------------------
# Module 1 — CSV Reader Configuration
# ---------------------------------------------------------------------------

#: Canonical column order for the creators CSV.
CSV_COLUMNS: tuple[str, ...] = ("email", "video_url")

#: Encoding used for all CSV reads/writes.
CSV_ENCODING: str = "utf-8"

#: Pragmatic email validation pattern.
EMAIL_PATTERN: str = r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"

#: Accepted YouTube URL formats:
YOUTUBE_URL_PATTERN: str = (
    r"^https://(?:www\.)?(?:"
    r"youtube\.com/watch\?v=(?P<id_long>[A-Za-z0-9_-]{11})(?:&\S*)?"
    r"|"
    r"youtu\.be/(?P<id_short>[A-Za-z0-9_-]{11})(?:\?\S*)?"
    r")$"
)

#: Maximum seconds to wait for a file lock before giving up.
LOCK_TIMEOUT_SECONDS: float = 10.0

#: Polling interval (seconds) while waiting to acquire a lock.
LOCK_CHECK_INTERVAL_SECONDS: float = 0.1

#: Standard logging format string.
LOG_FORMAT: str = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
LOG_DATE_FORMAT: str = "%Y-%m-%d %H:%M:%S"


# ---------------------------------------------------------------------------
# Module 3 — Thumbnail Downloader Configuration
# ---------------------------------------------------------------------------

#: Directory where downloaded thumbnails are stored.
DEFAULT_THUMBNAIL_DIR: Path = PROJECT_ROOT / "data" / "thumbnails"

#: Filename template for a saved thumbnail; formatted with ``video_id``.
THUMBNAIL_FILENAME_TEMPLATE: str = "{video_id}.jpg"

#: Total seconds to wait for a thumbnail HTTP response before giving up.
THUMBNAIL_REQUEST_TIMEOUT_SECONDS: float = 30.0

#: Maximum retry attempts for transient download failures.
THUMBNAIL_MAX_RETRY_ATTEMPTS: int = 3

#: Minimum seconds to wait between retry attempts (exponential back-off base).
THUMBNAIL_RETRY_WAIT_MIN_SECONDS: float = 1.0

#: Maximum seconds to wait between retry attempts.
THUMBNAIL_RETRY_WAIT_MAX_SECONDS: float = 8.0

#: Minimum acceptable file size in bytes.
THUMBNAIL_MIN_FILE_SIZE_BYTES: int = 1_024  # 1 KB

#: Image format strings accepted as valid thumbnails.
THUMBNAIL_ACCEPTED_IMAGE_FORMATS: frozenset[str] = frozenset(
    {"JPEG", "PNG", "WEBP", "GIF"}
)

#: HTTP status codes that indicate a permanent failure.
THUMBNAIL_PERMANENT_HTTP_ERRORS: frozenset[int] = frozenset({403, 404, 410})


# ---------------------------------------------------------------------------
# Qwen3-VL Multimodal Stage & Prompt Package Configuration
# ---------------------------------------------------------------------------

#: Target local Ollama multimodal vision model.
QWEN_MODEL_NAME: str = "qwen3-vl:8b-instruct"

#: Prompt engineering strategy version (v5 structured redesign blueprint).
QWEN_PROMPT_VERSION: str = "v5"

#: Ollama server API base URL.
OLLAMA_HOST: str = "http://localhost:11434"

#: Maximum seconds to wait for Ollama inference response before timing out.
QWEN_REQUEST_TIMEOUT_SECONDS: float = 180.0

#: Minimum character length for a valid Gemini prompt.
QWEN_MIN_PROMPT_LENGTH: int = 50

#: Directory where compiled prompt package JSON files are cached.
DEFAULT_PROMPT_PACKAGE_DIR: Path = PROJECT_ROOT / "data" / "prompt_packages"

#: Filename template for a saved prompt package report; formatted with ``video_id``.
PROMPT_PACKAGE_FILENAME_TEMPLATE: str = "{video_id}.json"


# ---------------------------------------------------------------------------
# Gemini Web App Browser Automation Configuration
# ---------------------------------------------------------------------------

#: Directory where generated thumbnail images are saved.
DEFAULT_GENERATED_THUMBNAIL_DIR: Path = PROJECT_ROOT / "data" / "generated_thumbnails"

#: Persistent browser profile directory for Gemini web session.
DEFAULT_BROWSER_PROFILE_DIR: Path = PROJECT_ROOT / "data" / "browser_profile"

#: Directory for storing automation debug artifacts (screenshots, logs).
DEFAULT_GEMINI_DEBUG_DIR: Path = PROJECT_ROOT / "data" / "gemini_automation_debug"

#: Gemini Web App target URL.
GEMINI_WEB_URL: str = "https://gemini.google.com/app"

#: Maximum seconds to wait for user to authenticate during manual login.
GEMINI_LOGIN_TIMEOUT_SECONDS: float = 300.0

#: Maximum seconds to wait for Gemini image generation to complete.
GEMINI_GENERATION_TIMEOUT_SECONDS: float = 240.0

#: Minimum acceptable byte size for generated thumbnail PNG.
MIN_GENERATED_IMAGE_SIZE_BYTES: int = 10_000

#: Maximum retry attempts for transient Gemini image generation failures.
GEMINI_MAX_RETRIES: int = 1

#: Recovery delay in seconds between Gemini generation retry attempts.
GEMINI_RETRY_DELAY_SECONDS: float = 3.0

#: Whether to automatically minimize the Chrome browser window on Windows during automation.
GEMINI_MINIMIZE_WINDOW: bool = True


# ---------------------------------------------------------------------------
# Phase 2 — Real Source Asset Extraction & Preservation Configuration
# ---------------------------------------------------------------------------

#: Directory where extracted source assets and manifests are stored.
DEFAULT_EXTRACTED_ASSETS_DIR: Path = PROJECT_ROOT / "data" / "extracted_assets"

#: Default local YOLO detector checkpoint path.
DEFAULT_YOLO_MODEL_PATH: Path = PROJECT_ROOT / "yolov8n.pt"

#: Log file used by Phase 2 Source Asset Extraction.
ASSET_EXTRACTION_LOG_PATH: Path = LOG_DIR / "asset_extraction.log"

#: Minimum bounding box dimension in pixels for an extracted asset.
MIN_ASSET_DIMENSION_PX: int = 15

#: Minimum detection confidence threshold.
DETECTION_CONFIDENCE_THRESHOLD: float = 0.25


# ---------------------------------------------------------------------------
# Phase 4 — Post-Generation Thumbnail Quality & Fidelity QA Configuration
# ---------------------------------------------------------------------------

#: Directory where QA reports and visualizations are stored.
DEFAULT_QA_DIR: Path = PROJECT_ROOT / "data" / "qa"

#: Log file used by Phase 4 QA Checker.
QA_LOG_PATH: Path = LOG_DIR / "thumbnail_qa.log"

#: Minimum overall score for PASS status (0-100 scale).
QA_PASS_SCORE_THRESHOLD: float = 75.0

#: Minimum overall score for REVIEW status (below which is FAIL).
QA_REVIEW_SCORE_THRESHOLD: float = 55.0


# ---------------------------------------------------------------------------
# Phase 5 — Intelligent QA-Driven Generation Controller Configuration
# ---------------------------------------------------------------------------

#: Maximum number of generation attempts allowed before stopping.
DEFAULT_MAX_GENERATION_ATTEMPTS: int = int(os.getenv("TAI_MAX_GENERATION_ATTEMPTS", "3"))

#: Log file used by Phase 5 Generation Controller.
CONTROLLER_LOG_PATH: Path = LOG_DIR / "generation_controller.log"




