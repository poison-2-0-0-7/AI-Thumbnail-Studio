"""
config.py
=========

Centralized configuration for the AI Thumbnail Studio pipeline (Modules 1–4).

Holds constants and path configurations shared across:
- Module 1: CSV Reader
- Module 2: YouTube Metadata Extractor
- Module 3: Thumbnail Downloader
- Module 4: Thumbnail Understanding Engine

This module has zero internal dependencies on other project modules.
"""

from __future__ import annotations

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

#: Log file used by Module 4 (Thumbnail Understanding Engine).
MODULE4_LOG_PATH: Path = LOG_DIR / "module4.log"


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
# Module 4 — Thumbnail Understanding Engine Configuration
# ---------------------------------------------------------------------------

#: Directory where structured thumbnail analysis JSON files are cached.
DEFAULT_ANALYSIS_DIR: Path = PROJECT_ROOT / "data" / "analysis"

#: Filename template for a saved analysis report; formatted with ``video_id``.
ANALYSIS_FILENAME_TEMPLATE: str = "{video_id}.json"

#: EasyOCR languages.
OCR_LANGUAGES: list[str] = ["en"]

#: Minimum OCR confidence to consider a text box.
OCR_MIN_CONFIDENCE: float = 0.30

#: High confidence threshold for OCR text.
OCR_CONFIDENT_THRESHOLD: float = 0.60

#: Local directory for caching OCR model weights.
OCR_MODEL_DIR: Path = PROJECT_ROOT / "data" / "models" / "ocr"

#: Ultralytics YOLO model checkpoint name.
DETECTOR_MODEL_NAME: str = "yolov8n.pt"

#: Minimum object detection confidence floor.
DETECTOR_CONFIDENCE_THRESHOLD: float = 0.40

#: Local directory for caching object detector weights.
DETECTOR_MODEL_DIR: Path = PROJECT_ROOT / "data" / "models" / "detector"

#: Dominant color palette size.
COLOR_PALETTE_SIZE: int = 5

#: YouTube duration badge safe zone exclusion rectangle (x_min, y_min, x_max, y_max).
YOUTUBE_BADGE_SAFE_ZONE: tuple[float, float, float, float] = (0.75, 0.80, 1.0, 1.0)

#: Rule of thirds power line tolerance band.
RULE_OF_THIRDS_TOLERANCE: float = 0.08


# ---------------------------------------------------------------------------
# Module 5 — Redesign Strategy Engine Configuration
# ---------------------------------------------------------------------------

#: Directory where structured redesign strategy JSON files are cached.
DEFAULT_STRATEGY_DIR: Path = PROJECT_ROOT / "data" / "redesign_strategies"

#: Filename template for a saved strategy report; formatted with ``video_id``.
STRATEGY_FILENAME_TEMPLATE: str = "{video_id}.json"

#: Log file used by Module 5 (Redesign Strategy Engine).
MODULE5_LOG_PATH: Path = LOG_DIR / "module5.log"

#: Target canvas area fraction for primary focal subject.
TARGET_SUBJECT_AREA_RATIO: float = 0.25

#: Target small-screen mobile clarity score floor.
TARGET_MOBILE_CLARITY_SCORE: float = 0.70

#: Target text readability score floor.
TARGET_TEXT_READABILITY_SCORE: float = 0.75

#: Target unoccluded negative space fraction.
TARGET_NEGATIVE_SPACE_RATIO: float = 0.35

#: Target luminance contrast ratio floor.
TARGET_CONTRAST_RATIO: float = 0.65


# ---------------------------------------------------------------------------
# Module 6 — Gemini Prompt Builder Configuration
# ---------------------------------------------------------------------------

#: Directory where compiled prompt package JSON files are cached.
DEFAULT_PROMPT_PACKAGE_DIR: Path = PROJECT_ROOT / "data" / "prompt_packages"

#: Filename template for a saved prompt package report; formatted with ``video_id``.
PROMPT_PACKAGE_FILENAME_TEMPLATE: str = "{video_id}.json"

#: Log file used by Module 6 (Gemini Prompt Builder).
MODULE6_LOG_PATH: Path = LOG_DIR / "module6.log"

#: Prompt compiler version tag.
COMPILER_VERSION: str = "6.0.0"


