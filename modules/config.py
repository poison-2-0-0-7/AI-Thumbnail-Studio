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

#: Production context size for Qwen3-VL (Phase G permanent promotion: 8192 tokens).
QWEN_DEFAULT_CONTEXT: int = 8192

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

#: Persistent browser profile directory for single-profile fallback.
DEFAULT_BROWSER_PROFILE_DIR: Path = PROJECT_ROOT / "data" / "browser_profile"

#: Base directory for multi-account browser profiles.
DEFAULT_BROWSER_PROFILES_DIR: Path = PROJECT_ROOT / "data" / "browser_profiles"

#: Dedicated browser profile directory for Account 1.
ACCOUNT_1_PROFILE_DIR: Path = DEFAULT_BROWSER_PROFILES_DIR / "account_1"

#: Dedicated browser profile directory for Account 2.
ACCOUNT_2_PROFILE_DIR: Path = DEFAULT_BROWSER_PROFILES_DIR / "account_2"


#: Directory for storing automation debug artifacts (screenshots, logs).
DEFAULT_GEMINI_DEBUG_DIR: Path = PROJECT_ROOT / "data" / "gemini_automation_debug"

#: Gemini Web App target URL.
GEMINI_WEB_URL: str = "https://gemini.google.com/app"

# ---------------------------------------------------------------------------
# Phase 7.1 — Canvas Contract & Normalization Settings
# ---------------------------------------------------------------------------
#: Target YouTube thumbnail width in pixels.
TARGET_CANVAS_WIDTH: int = 1280

#: Target YouTube thumbnail height in pixels.
TARGET_CANVAS_HEIGHT: int = 720

#: Target 16:9 aspect ratio.
TARGET_ASPECT_RATIO: float = 16.0 / 9.0  # 1.7777777777777777

#: Configurable tolerance for 16:9 aspect ratio validation.
ASPECT_RATIO_TOLERANCE: float = 0.05

# ---------------------------------------------------------------------------
# Phase 7.2 — Gemini Input Asset Strategy Settings
# ---------------------------------------------------------------------------
#: Asset reference mode for Gemini uploads. Options: "source_only", "targeted", "all".
#: Default production mode: "source_only" (uploads only original thumbnail, using blueprint text for Tier-1 rules).
ASSET_REFERENCE_MODE: str = "source_only"


#: Maximum seconds to wait for user to authenticate during manual login.
GEMINI_LOGIN_TIMEOUT_SECONDS: float = 300.0

#: Maximum seconds to wait for Gemini image generation to complete (Hard Safety Timeout).
GEMINI_GENERATION_TIMEOUT_SECONDS: float = 360.0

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
DEFAULT_MAX_GENERATION_ATTEMPTS: int = int(os.getenv("TAI_MAX_GENERATION_ATTEMPTS", "1"))


#: Log file used by Phase 5 Generation Controller.
CONTROLLER_LOG_PATH: Path = LOG_DIR / "generation_controller.log"


# ---------------------------------------------------------------------------
# Phase 6 — Creative Thumbnail Quality Judge Configuration
# ---------------------------------------------------------------------------

#: Log file used by Phase 6 Creative Judge.
CREATIVE_JUDGE_LOG_PATH: Path = LOG_DIR / "creative_judge.log"

#: Minimum overall creative score for ACCEPT status (0-100 scale).
CREATIVE_PASS_SCORE_THRESHOLD: float = 80.0

#: Minimum overall creative score for REVIEW/REGENERATE boundary.
CREATIVE_REVIEW_SCORE_THRESHOLD: float = 60.0

#: Maximum allowable major creative issues for an ACCEPT decision.
CREATIVE_MAX_MAJOR_ISSUES_FOR_ACCEPT: int = 1

#: Score cap applied when thumbnail is classified as EDITED_PHOTOGRAPH_WITH_TEXT without exceptional art direction.
CREATIVE_EDITED_PHOTO_SCORE_CAP: float = 74.0

#: Hard gate thresholds for core creative dimensions to achieve ACCEPT status.
CREATIVE_GATE_THRESHOLDS: dict[str, float] = {
    "subject_dominance": 75.0,
    "composition_flow": 75.0,
    "story_clarity": 75.0,
    "visual_impact": 70.0,
    "thumbnail_aesthetic": 75.0,
    "mobile_readability": 70.0,
    "scroll_stop_power": 70.0,
}

#: Calibrated weights for the 10 creative evaluation dimensions (sum to 1.0).
#: Heavily prioritizes Subject Dominance and Composition over cosmetic polish.
CREATIVE_DIMENSION_WEIGHTS: dict[str, float] = {
    "subject_dominance": 0.20,
    "composition_flow": 0.20,
    "scroll_stop_power": 0.12,
    "visual_impact": 0.12,
    "story_clarity": 0.11,
    "typography_hierarchy": 0.09,
    "asset_utilization": 0.08,
    "background_control": 0.04,
    "thumbnail_aesthetic": 0.02,
    "mobile_readability": 0.02,
}


# ---------------------------------------------------------------------------
# Phase 10 — Creative Prompt Compiler & Prompt Budget Configuration
# ---------------------------------------------------------------------------

#: Target maximum length in characters for compiled Gemini prompts.
GEMINI_PROMPT_TARGET_MAX_LENGTH: int = 2000

#: Hard maximum length in characters for any compiled Gemini prompt.
GEMINI_PROMPT_HARD_MAX_LENGTH: int = 8000



#: Whether conditional hero-asset escalation mode is enabled. Default: False (OFF).
CREATIVE_ESCALATION_MODE: bool = os.getenv("TAI_CREATIVE_ESCALATION_MODE", "false").lower() in ("true", "1", "yes")

#: Minimum attempt index required to trigger conditional hero-asset escalation.
CREATIVE_ESCALATION_MIN_ATTEMPT: int = 2


# ---------------------------------------------------------------------------
# Phase 12 — Pre-Gemini Composition Engine Configuration
# ---------------------------------------------------------------------------

#: Directory where pre-Gemini composed source images and metadata are stored.
DEFAULT_COMPOSITION_DIR: Path = PROJECT_ROOT / "data" / "compositions"

#: Whether pre-Gemini smart composition is enabled.
PRE_GEMINI_COMPOSITION_ENABLED: bool = os.getenv("TAI_PRE_GEMINI_COMPOSITION", "true").lower() in ("true", "1", "yes")

#: Target minimum visual dominance percentage for hero subject.
HERO_DOMINANCE_MIN: float = 0.55

#: Target maximum visual dominance percentage for hero subject.
HERO_DOMINANCE_MAX: float = 0.70


# ---------------------------------------------------------------------------
# Phase 18 — Production Pipeline Strategy Configuration
# ---------------------------------------------------------------------------

#: Pipeline creative strategy modes.
STRATEGY_GEMINI_AUTONOMOUS: str = "GEMINI_AUTONOMOUS"
STRATEGY_NATIVE_COMPOSITOR: str = "NATIVE_COMPOSITOR"
STRATEGY_GEMINI_TARGETED_REFERENCE: str = "GEMINI_TARGETED_REFERENCE"

PIPELINE_CREATIVE_STRATEGIES: tuple[str, ...] = (
    STRATEGY_GEMINI_AUTONOMOUS,
    STRATEGY_NATIVE_COMPOSITOR,
    STRATEGY_GEMINI_TARGETED_REFERENCE,
)

#: Default primary production pipeline generation strategy.
DEFAULT_PIPELINE_STRATEGY: str = STRATEGY_GEMINI_AUTONOMOUS

#: Active pipeline generation strategy (environment controllable).
PIPELINE_CREATIVE_STRATEGY: str = os.getenv("TAI_PIPELINE_STRATEGY", DEFAULT_PIPELINE_STRATEGY)

#: Maximum targeted reference assets uploaded during escalation mode.
MAX_TARGETED_ESCALATION_ASSETS: int = 2

