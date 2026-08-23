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
import threading
from pathlib import Path


# ---------------------------------------------------------------------------
# Filesystem layout & Environment Loader
# ---------------------------------------------------------------------------

#: Root of the project. config.py lives in <root>/modules/, so the parent of
#: the parent directory is the project root.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

# Safe standard-library .env loader
_env_file = PROJECT_ROOT / ".env"
if _env_file.exists() and _env_file.is_file():
    try:
        for _line in _env_file.read_text(encoding="utf-8").splitlines():
            _line = _line.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _k, _v = _line.split("=", 1)
            _k = _k.strip()
            _v = _v.strip()
            if (_v.startswith('"') and _v.endswith('"')) or (_v.startswith("'") and _v.endswith("'")):
                _v = _v[1:-1]
            if _k and _k not in os.environ:
                os.environ[_k] = _v
    except Exception:
        pass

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

#: Maximum seconds to wait for Gemini image generation to complete (Hard Safety Timeout: 390.0s / 6.5 minutes).
GEMINI_GENERATION_TIMEOUT_SECONDS: float = 390.0

#: Minimum acceptable byte size for generated thumbnail PNG.
MIN_GENERATED_IMAGE_SIZE_BYTES: int = 10_000

#: Maximum retry attempts for transient Gemini image generation failures.
GEMINI_MAX_RETRIES: int = 1

#: Recovery delay in seconds between Gemini generation retry attempts.
GEMINI_RETRY_DELAY_SECONDS: float = 3.0

#: Whether to automatically minimize the Chrome browser window on Windows during automation.
GEMINI_MINIMIZE_WINDOW: bool = True

# ---------------------------------------------------------------------------
# Gemini Multi-Account Multi-Tab Worker Pool Concurrency Configuration
# ---------------------------------------------------------------------------

#: Concurrency mode: "pool" (default worker pool) or "single" (emergency fallback).
GEMINI_CONCURRENCY_MODE: str = os.getenv("GEMINI_CONCURRENCY_MODE", "pool").strip().lower()

#: Maximum concurrent workers for Gemini Account 1 (Profile 1).
GEMINI_ACCOUNT_1_MAX_WORKERS: int = int(os.getenv("GEMINI_ACCOUNT_1_MAX_WORKERS", "2"))

#: Maximum concurrent workers for Gemini Account 2 (Profile 2).
GEMINI_ACCOUNT_2_MAX_WORKERS: int = int(os.getenv("GEMINI_ACCOUNT_2_MAX_WORKERS", "2"))

#: Global safety limit for maximum total concurrent Gemini generation workers across all accounts.
GEMINI_MAX_TOTAL_CONCURRENCY: int = int(os.getenv("GEMINI_MAX_TOTAL_CONCURRENCY", "4"))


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

# ---------------------------------------------------------------------------
# Phase N.4 — Before/After Thumbnail Compositor Configuration
# ---------------------------------------------------------------------------

#: Design source-of-truth reference template for Before/After compositor.
DEFAULT_REFERENCE_TEMPLATE_PATH: Path = PROJECT_ROOT / "docs" / "YT thumbnail sample before vs after.png"

# ---------------------------------------------------------------------------
# Phase N.7 — YouTube Home Screen Mockup Configuration
# ---------------------------------------------------------------------------

#: Directory where static placeholder thumbnail assets for YouTube home screen mockup are stored.
DEFAULT_MOCKUP_ASSETS_DIR: Path = PROJECT_ROOT / "data" / "assets" / "mockup_placeholders"

#: Design source-of-truth reference base image for YouTube home screen mockup.
DEFAULT_REFERENCE_MOCKUP_PATH: Path = PROJECT_ROOT / "docs" / "youtube_home_reference.png"


# ---------------------------------------------------------------------------
# Phase N.10.5 — Hybrid Concurrent Pipeline Configuration
# ---------------------------------------------------------------------------

#: Default worker count for FetchPool (M1/M2/M3 network-heavy work).
DEFAULT_FETCH_WORKERS: int = int(os.getenv("TAI_FETCH_WORKERS", "8"))

#: Default worker count for VisionPool (Qwen prompt & P2 asset extraction).
DEFAULT_VISION_WORKERS: int = int(os.getenv("TAI_VISION_WORKERS", "2"))

#: Maximum concurrent Qwen/Ollama inference requests (VRAM safety mutex).
DEFAULT_QWEN_CONCURRENCY: int = int(os.getenv("TAI_QWEN_CONCURRENCY", "1"))

#: Default worker count for GeminiPool (bounded by 2 browser profiles).
DEFAULT_GEMINI_WORKERS: int = int(os.getenv("TAI_GEMINI_WORKERS", "2"))

#: Default worker count for OutreachPool (N.7/N.8/N.9 compositing & drafts).
DEFAULT_OUTREACH_WORKERS: int = int(os.getenv("TAI_OUTREACH_WORKERS", "4"))

#: Bounded queue maximum capacities for stage backpressure.
FETCH_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_FETCH_QUEUE_MAX_SIZE", "10"))
VISION_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_VISION_QUEUE_MAX_SIZE", "5"))
GEMINI_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_GEMINI_QUEUE_MAX_SIZE", "4"))
OUTREACH_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_OUTREACH_QUEUE_MAX_SIZE", "10"))

#: Global semaphore limiting concurrent Qwen/Ollama inference requests to protect GPU VRAM.
QWEN_OLLAMA_SEMAPHORE: threading.Semaphore = threading.Semaphore(DEFAULT_QWEN_CONCURRENCY)


# ---------------------------------------------------------------------------
# Phase N.10.8 — Email Draft Provider Configuration
# ---------------------------------------------------------------------------

#: Active Email Draft Provider strategy ("titan" or "gmail"). Default: "titan".
EMAIL_PROVIDER: str = os.getenv("TAI_EMAIL_PROVIDER", os.getenv("EMAIL_PROVIDER", "titan")).lower()

#: Titan Email IMAP account configuration.
TITAN_EMAIL: str = os.getenv("TITAN_EMAIL", "afsar@aithumbnailstudio.in")
TITAN_IMAP_HOST: str = os.getenv("TITAN_IMAP_HOST", "imap.titan.email")
TITAN_IMAP_PORT: int = int(os.getenv("TITAN_IMAP_PORT", "993"))
TITAN_DRAFTS_FOLDER: str = os.getenv("TITAN_DRAFTS_FOLDER", "Drafts")


# ---------------------------------------------------------------------------
# Module 0 — YouTube Prospect Discovery Configuration
# ---------------------------------------------------------------------------

#: File path for persisting Module 0 evaluated prospect history.
MODULE0_PROSPECTS_DB_PATH: Path = PROJECT_ROOT / "data" / "prospects.json"

#: File path for persisting Module 0 rejected candidate logs.
MODULE0_REJECTED_DB_PATH: Path = PROJECT_ROOT / "data" / "rejected_prospects.json"

#: Directory for storing Module 0 prospect evaluation artifacts.
MODULE0_QA_DIR: Path = PROJECT_ROOT / "data" / "prospect_qa"

#: Minimum subscriber count for target channels.
MODULE0_MIN_SUBSCRIBERS: int = int(os.getenv("TAI_MODULE0_MIN_SUBSCRIBERS", "5000"))

#: Maximum subscriber count for target channels (sweet spot for outreach response).
MODULE0_MAX_SUBSCRIBERS: int = int(os.getenv("TAI_MODULE0_MAX_SUBSCRIBERS", "500000"))

#: Minimum view count for candidate videos.
MODULE0_MIN_VIEWS: int = int(os.getenv("TAI_MODULE0_MIN_VIEWS", "1000"))

#: Maximum video age in days (only target recently uploaded videos).
MODULE0_MAX_VIDEO_AGE_DAYS: int = int(os.getenv("TAI_MODULE0_MAX_VIDEO_AGE_DAYS", "21"))

#: Minimum redesign opportunity score (0-100) required for qualification (Default: 80.0).
MODULE0_MIN_REDESIGN_OPPORTUNITY_SCORE: float = float(
    os.getenv("TAI_MODULE0_MIN_REDESIGN_OPPORTUNITY_SCORE", "80.0")
)

#: Minimum thumbnail weakness score (0-100) required for qualification (Default: 75.0).
MODULE0_MIN_THUMBNAIL_WEAKNESS_SCORE: float = float(
    os.getenv("TAI_MODULE0_MIN_THUMBNAIL_WEAKNESS_SCORE", "75.0")
)

#: Maximum current thumbnail quality score (0-100) allowed for qualification (Default: 55.0).
MODULE0_MAX_CURRENT_THUMBNAIL_QUALITY_SCORE: float = float(
    os.getenv("TAI_MODULE0_MAX_CURRENT_THUMBNAIL_QUALITY_SCORE", "55.0")
)

#: Legacy redesign potential threshold alias (points to MODULE0_MIN_REDESIGN_OPPORTUNITY_SCORE).
MODULE0_MIN_REDESIGN_POTENTIAL: float = MODULE0_MIN_REDESIGN_OPPORTUNITY_SCORE

#: Minimum email confidence score (0.0-1.0) required for qualification.
MODULE0_MIN_EMAIL_CONFIDENCE: float = float(os.getenv("TAI_MODULE0_MIN_EMAIL_CONFIDENCE", "0.7"))

#: Minimum overall opportunity score (0-100) required for qualification.
MODULE0_MIN_OPPORTUNITY_SCORE: float = float(os.getenv("TAI_MODULE0_MIN_OPPORTUNITY_SCORE", "70.0"))

#: Maximum candidates processed per Module 0 prospecting run.
MODULE0_MAX_CANDIDATES_PER_RUN: int = int(os.getenv("TAI_MODULE0_MAX_CANDIDATES_PER_RUN", "50"))

#: Maximum discovery search API retry attempts.
MODULE0_DISCOVERY_MAX_RETRIES: int = int(os.getenv("TAI_MODULE0_DISCOVERY_MAX_RETRIES", "3"))

#: Timeout in seconds for discovery API and scraping requests.
MODULE0_REQUEST_TIMEOUT_SECONDS: float = float(os.getenv("TAI_MODULE0_REQUEST_TIMEOUT_SECONDS", "15.0"))

#: Optional YouTube Data API v3 key from environment.
YOUTUBE_API_KEY: str = os.getenv("YOUTUBE_API_KEY", os.getenv("TAI_YOUTUBE_API_KEY", ""))

#: Enable pipelined concurrent processing for Module 0.
MODULE0_CONCURRENT: bool = os.getenv("TAI_MODULE0_CONCURRENT", "true").lower() in ("true", "1", "yes")

#: Bounded worker count for Module 0 I/O operations (thumbnail downloading & website email searching).
MODULE0_IO_WORKERS: int = int(os.getenv("TAI_MODULE0_IO_WORKERS", "4"))

#: Bounded worker count for Module 0 local Qwen vision AI evaluations (default 1 to protect RTX 4060 GPU VRAM).
MODULE0_VISION_WORKERS: int = int(os.getenv("TAI_MODULE0_VISION_WORKERS", "1"))

#: Multiplier for preloading Telegram human approval candidates (Default: 10x target Titan drafts).
MODULE0_PREFETCH_MULTIPLIER: int = int(os.getenv("TAI_MODULE0_PREFETCH_MULTIPLIER", "10"))

#: Maximum safety threshold cap for preloaded Telegram human approval queue (Default: 50).
MODULE0_MAX_APPROVAL_BUFFER: int = int(os.getenv("TAI_MODULE0_MAX_APPROVAL_BUFFER", "50"))

#: Minimum threshold floor for preloaded Telegram human approval queue (Default: 3).
MODULE0_MIN_APPROVAL_BUFFER: int = int(os.getenv("TAI_MODULE0_MIN_APPROVAL_BUFFER", "3"))

#: Default search queries / niche topics for candidate video discovery.
MODULE0_DEFAULT_SEARCH_QUERIES: tuple[str, ...] = (
    "fastapi tutorial project",
    "rust programming for beginners",
    "docker devops crash course",
    "react native app building",
    "indie game devlog unity",
    "cybersecurity homelab setup",
    "machine learning model deployment",
    "system design real world example",
    "neovim configuration guide",
    "flutter app from scratch",
    "nextjs full stack build",
    "golang microservices tutorial",
    "unreal engine 5 beginner guide",
    "sql query optimization tutorial",
    "kubernetes hands on tutorial",
    "tailwind css design system",
    "python automation project",
    "typescript advanced tutorial",
    "embedded systems c++ project",
    "cloud architecture AWS tutorial",
)

#: Maximum candidate search results returned per search query.
MODULE0_RESULTS_PER_QUERY: int = int(os.getenv("TAI_MODULE0_RESULTS_PER_QUERY", "10"))

#: Dedicated browser profile directory for Module 0 Video Card Selector.
MODULE0_BROWSER_PROFILE_DIR: Path = PROJECT_ROOT / "data" / "browser_profiles" / "module_0"

#: Root directory for multi-account browser profile pool.
MODULE0_BROWSER_PROFILES_DIR: Path = PROJECT_ROOT / "data" / "browser_profiles" / "youtube_pool"

#: Dedicated browser profile directory for Module 0B Email Researcher Workspace.
MODULE0B_EMAIL_RESEARCH_PROFILE_DIR: Path = PROJECT_ROOT / "data" / "browser_profiles" / "module_0b_email"

#: Backward-compatible alias pointing to Module 0 Video Card Selector profile.
MODULE0B_BROWSER_PROFILE_DIR: Path = MODULE0_BROWSER_PROFILE_DIR

#: Persistent JSON file path for Module 0B selected candidates state across process restarts.
MODULE0B_SELECTION_STATE_PATH: Path = PROJECT_ROOT / "data" / "module_0b_selections.json"

#: Number of dedicated Google browser profiles in the rotation pool (default: 4).
MODULE0_BROWSER_ACCOUNTS_COUNT: int = int(os.getenv("TAI_MODULE0_BROWSER_ACCOUNTS_COUNT", "4"))

#: Whether to run Module 0 browser automation in headless mode (default: True).
MODULE0_BROWSER_HEADLESS: bool = os.getenv("TAI_MODULE0_BROWSER_HEADLESS", "true").lower() in ("true", "1", "yes")

#: Navigation timeout in seconds for YouTube channel pages.
MODULE0_PAGE_NAV_TIMEOUT_SECONDS: float = float(os.getenv("TAI_MODULE0_PAGE_NAV_TIMEOUT", "30.0"))

#: Element wait timeout in seconds for YouTube UI controls.
MODULE0_ELEMENT_TIMEOUT_SECONDS: float = float(os.getenv("TAI_MODULE0_ELEMENT_TIMEOUT", "10.0"))

#: Maximum seconds to wait for YouTube verification/reCAPTCHA completion.
MODULE0_VERIFICATION_TIMEOUT_SECONDS: float = float(os.getenv("TAI_MODULE0_VERIFICATION_TIMEOUT", "45.0"))

# ==============================================================================
# TELEGRAM TITAN OUTREACH MONITOR BOT CONFIGURATION (READ-ONLY)
# ==============================================================================
#: Telegram Bot Token for Titan Outreach Monitor Bot.
TELEGRAM_MONITOR_BOT_TOKEN: str = os.getenv("TELEGRAM_MONITOR_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))

#: User's personal Telegram Chat ID.
TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")

#: Whether Titan Outreach Monitor Telegram Bot is active.
TELEGRAM_MONITOR_ENABLED: bool = bool(TELEGRAM_MONITOR_BOT_TOKEN and TELEGRAM_CHAT_ID)

#: Polling interval (seconds) for Titan IMAP watcher background synchronization.
TITAN_MONITOR_POLL_INTERVAL_SECONDS: float = float(os.getenv("TITAN_MONITOR_POLL_INTERVAL_SECONDS", "60.0"))

#: Telegram Bot Token for Results Bot.
TELEGRAM_RESULTS_BOT_TOKEN: str = os.getenv("TELEGRAM_RESULTS_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))

#: Telegram Bot Token for Approval Bot.
TELEGRAM_APPROVAL_BOT_TOKEN: str = os.getenv("TELEGRAM_APPROVAL_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))

#: Telegram Bot Token for Commander Bot.
TELEGRAM_COMMANDER_BOT_TOKEN: str = os.getenv("TELEGRAM_COMMANDER_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))

#: Telegram Bot Token for Progress Bot.
TELEGRAM_PROGRESS_BOT_TOKEN: str = os.getenv("TELEGRAM_PROGRESS_BOT_TOKEN", os.getenv("TELEGRAM_BOT_TOKEN", ""))

