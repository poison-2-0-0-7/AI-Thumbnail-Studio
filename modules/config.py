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

import hashlib
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from loguru import logger


# ---------------------------------------------------------------------------
# Filesystem layout & Environment Loader
# ---------------------------------------------------------------------------

#: Root of the project. config.py lives in <root>/modules/, so the parent of
#: the parent directory is the project root.
if getattr(sys, "frozen", False):
    # Running in a PyInstaller bundle
    _exe_dir = Path(sys.executable).resolve().parent
    if (_exe_dir / ".env").exists() or (_exe_dir / "data").exists():
        PROJECT_ROOT: Path = _exe_dir
    elif (_exe_dir.parent / ".env").exists() or (_exe_dir.parent / "data").exists():
        PROJECT_ROOT: Path = _exe_dir.parent
    elif (Path.cwd() / ".env").exists() or (Path.cwd() / "data").exists():
        PROJECT_ROOT: Path = Path.cwd()
    else:
        PROJECT_ROOT: Path = _exe_dir
else:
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


def resolve_gui_python_executable() -> str:
    """
    Resolves a direct, non-alias GUI Python binary (`pythonw.exe`) on Windows.
    Guarantees:
    1. Subsystem is IMAGE_SUBSYSTEM_WINDOWS_GUI: Never allocates or attaches a console/terminal window.
    2. Direct file path: Bypasses App Execution Alias shims (e.g. `AppData\\Local\\Microsoft\\WindowsApps\\...`)
       which cause Windows 11 Windows Terminal to open a blank terminal tab.
    3. Cross-platform safe: falls back to sys.executable on non-Windows or if pythonw is unavailable.
    """
    if sys.platform != "win32":
        return sys.executable

    candidates = [
        Path(sys.base_exec_prefix) / "pythonw.exe",
        Path(sys.exec_prefix) / "pythonw.exe",
        Path(sys.executable).parent / "pythonw.exe",
        Path(sys.base_exec_prefix) / "python.exe",
        Path(sys.exec_prefix) / "python.exe",
        Path(sys.executable),
    ]
    for c in candidates:
        try:
            if c.exists() and c.is_file():
                return str(c.resolve())
        except Exception:
            continue
    return sys.executable


def patch_playwright_windows_driver_transport() -> bool:
    """
    Patches Playwright's PipeTransport on Windows to ensure the driver subprocess
    (node.exe) is always spawned with CREATE_NO_WINDOW.
    
    Prevents Windows 11 Windows Terminal (or conhost) from launching an empty,
    blank console window with title 'C:\\Program Files\\WindowsApps\\...' during
    Module 0B or any Playwright automation session.
    """
    if sys.platform != "win32":
        return False

    try:
        import playwright._impl._transport as pw_transport
        if getattr(pw_transport.PipeTransport, "_tai_no_window_patched", False):
            return True

        orig_connect = pw_transport.PipeTransport.connect

        async def _connect_with_no_window(self: Any) -> None:
            import asyncio
            import subprocess
            self._stopped_future = asyncio.Future()
            try:
                env = pw_transport.get_driver_env()
                if getattr(sys, "frozen", False) or globals().get("__compiled__"):
                    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")

                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE

                creationflags = subprocess.CREATE_NO_WINDOW

                executable_path, entrypoint_path = pw_transport.compute_driver_executable()
                self._proc = await asyncio.create_subprocess_exec(
                    executable_path,
                    entrypoint_path,
                    "run-driver",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=pw_transport._get_stderr_fileno(),
                    limit=32768,
                    env=env,
                    startupinfo=startupinfo,
                    creationflags=creationflags,
                )
            except Exception as exc:
                self.on_error_future.set_exception(exc)
                raise exc

            self._output = self._proc.stdin

        pw_transport.PipeTransport.connect = _connect_with_no_window
        pw_transport.PipeTransport._tai_no_window_patched = True
        return True
    except Exception as exc:
        return False


# Auto-apply Playwright driver patch upon configuration loading
if sys.platform == "win32":
    patch_playwright_windows_driver_transport()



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
    r"youtube\.com/watch\?(?:[^&]*&)*v=(?P<id_long>[A-Za-z0-9_-]{11})(?:[&?#\s].*)?"
    r"|"
    r"youtube\.com/shorts/(?P<id_shorts>[A-Za-z0-9_-]{11})(?:[?#/\s].*)?"
    r"|"
    r"youtu\.be/(?P<id_short>[A-Za-z0-9_-]{11})(?:[?#/\s].*)?"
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

#: Base directory for multi-account browser profiles.
DEFAULT_BROWSER_PROFILES_DIR: Path = Path(
    os.getenv("TAI_BROWSER_PROFILES_DIR")
    or os.getenv("GEMINI_BROWSER_PROFILES_DIR")
    or str(PROJECT_ROOT / "data" / "browser_profiles")
).resolve()

#: Dedicated persistent browser profile directory for Account 1.
_acc1_env = os.getenv("TAI_ACCOUNT_1_PROFILE_DIR") or os.getenv("GEMINI_ACCOUNT_1_PROFILE_DIR")
if _acc1_env:
    ACCOUNT_1_PROFILE_DIR: Path = Path(_acc1_env).resolve()
elif (DEFAULT_BROWSER_PROFILES_DIR / "account_1").exists():
    ACCOUNT_1_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_1").resolve()
elif (PROJECT_ROOT / "data" / "browser_profile").exists():
    ACCOUNT_1_PROFILE_DIR: Path = (PROJECT_ROOT / "data" / "browser_profile").resolve()
else:
    ACCOUNT_1_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_1").resolve()

#: Dedicated persistent browser profile directory for Account 2.
_acc2_env = os.getenv("TAI_ACCOUNT_2_PROFILE_DIR") or os.getenv("GEMINI_ACCOUNT_2_PROFILE_DIR")
if _acc2_env:
    ACCOUNT_2_PROFILE_DIR: Path = Path(_acc2_env).resolve()
elif (DEFAULT_BROWSER_PROFILES_DIR / "account_2").exists():
    ACCOUNT_2_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_2").resolve()
elif (PROJECT_ROOT / "data" / "browser_profile_account2").exists():
    ACCOUNT_2_PROFILE_DIR: Path = (PROJECT_ROOT / "data" / "browser_profile_account2").resolve()
else:
    ACCOUNT_2_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_2").resolve()

#: Dedicated persistent browser profile directory for Account 3.
_acc3_env = os.getenv("TAI_ACCOUNT_3_PROFILE_DIR") or os.getenv("GEMINI_ACCOUNT_3_PROFILE_DIR")
if _acc3_env:
    ACCOUNT_3_PROFILE_DIR: Path = Path(_acc3_env).resolve()
elif (DEFAULT_BROWSER_PROFILES_DIR / "account_3").exists():
    ACCOUNT_3_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_3").resolve()
elif (PROJECT_ROOT / "data" / "browser_profile_account3").exists():
    ACCOUNT_3_PROFILE_DIR: Path = (PROJECT_ROOT / "data" / "browser_profile_account3").resolve()
else:
    ACCOUNT_3_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_3").resolve()

#: Dedicated persistent browser profile directory for Account 4.
_acc4_env = os.getenv("TAI_ACCOUNT_4_PROFILE_DIR") or os.getenv("GEMINI_ACCOUNT_4_PROFILE_DIR")
if _acc4_env:
    ACCOUNT_4_PROFILE_DIR: Path = Path(_acc4_env).resolve()
elif (DEFAULT_BROWSER_PROFILES_DIR / "account_4").exists():
    ACCOUNT_4_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_4").resolve()
elif (PROJECT_ROOT / "data" / "browser_profile_account4").exists():
    ACCOUNT_4_PROFILE_DIR: Path = (PROJECT_ROOT / "data" / "browser_profile_account4").resolve()
else:
    ACCOUNT_4_PROFILE_DIR: Path = (DEFAULT_BROWSER_PROFILES_DIR / "account_4").resolve()

#: Authoritative four-account profile directory mapping.
GEMINI_ACCOUNT_PROFILE_MAP: Dict[str, Path] = {
    "ACCOUNT_1": ACCOUNT_1_PROFILE_DIR,
    "ACCOUNT_2": ACCOUNT_2_PROFILE_DIR,
    "ACCOUNT_3": ACCOUNT_3_PROFILE_DIR,
    "ACCOUNT_4": ACCOUNT_4_PROFILE_DIR,
}

def get_canonical_gemini_profile_path(account_id_or_slot: Union[str, int]) -> Path:
    """
    Authoritatively resolve a Gemini account identifier or slot index (1..4)
    to its canonical absolute persistent browser profile directory.
    """
    if isinstance(account_id_or_slot, int):
        slot = ((account_id_or_slot - 1) % 4) + 1
        return GEMINI_ACCOUNT_PROFILE_MAP.get(f"ACCOUNT_{slot}", ACCOUNT_1_PROFILE_DIR)
    
    raw = str(account_id_or_slot).strip().upper()
    if raw in ("1", "ACCOUNT_1", "GEMINI_1", "GEMINI_ACCOUNT_1", "ACCOUNT1"):
        return ACCOUNT_1_PROFILE_DIR
    if raw in ("2", "ACCOUNT_2", "GEMINI_2", "GEMINI_ACCOUNT_2", "ACCOUNT2"):
        return ACCOUNT_2_PROFILE_DIR
    if raw in ("3", "ACCOUNT_3", "GEMINI_3", "GEMINI_ACCOUNT_3", "ACCOUNT3"):
        return ACCOUNT_3_PROFILE_DIR
    if raw in ("4", "ACCOUNT_4", "GEMINI_4", "GEMINI_ACCOUNT_4", "ACCOUNT4"):
        return ACCOUNT_4_PROFILE_DIR
    return GEMINI_ACCOUNT_PROFILE_MAP.get(raw, ACCOUNT_1_PROFILE_DIR)

def get_account_id_for_profile_path(profile_path: Union[str, Path]) -> Optional[str]:
    """
    Authoritatively reverse-map a browser profile directory to its account ID (ACCOUNT_1..ACCOUNT_4).
    """
    try:
        resolved = Path(profile_path).resolve()
    except Exception:
        return None

    for acc_id, p in GEMINI_ACCOUNT_PROFILE_MAP.items():
        try:
            if p.resolve() == resolved:
                return acc_id
        except Exception:
            continue

    # Fallback by directory name
    name = resolved.name.lower()
    if "account_1" in name:
        return "ACCOUNT_1"
    if "account_2" in name:
        return "ACCOUNT_2"
    if "account_3" in name:
        return "ACCOUNT_3"
    if "account_4" in name:
        return "ACCOUNT_4"
    return None

#: Persistent browser profile directory for single-profile / primary Gemini automation.
#: Resolves to TAI_BROWSER_PROFILE_DIR / GEMINI_BROWSER_PROFILE_DIR if explicitly configured,
#: or defaults to ACCOUNT_1_PROFILE_DIR (the primary persistent authenticated profile).
_custom_single_profile = os.getenv("TAI_BROWSER_PROFILE_DIR") or os.getenv("GEMINI_BROWSER_PROFILE_DIR")
if _custom_single_profile:
    DEFAULT_BROWSER_PROFILE_DIR: Path = Path(_custom_single_profile).resolve()
else:
    DEFAULT_BROWSER_PROFILE_DIR: Path = ACCOUNT_1_PROFILE_DIR


#: Directory for storing automation debug artifacts (screenshots, logs).
DEFAULT_GEMINI_DEBUG_DIR: Path = PROJECT_ROOT / "data" / "gemini_automation_debug"

#: Gemini Web App target URL.
GEMINI_WEB_URL: str = "https://gemini.google.com/app"

# ---------------------------------------------------------------------------
# Phase 7.0 — Authoritative Production Model Configuration & Flash Mode Lock
# ---------------------------------------------------------------------------
#: Authoritative locked production Gemini generation model mode.
PRODUCTION_GEMINI_MODE: str = "FLASH"

#: Validated thinking configuration level for Gemini 3.8 Flash generation.
VALIDATED_GEMINI_THINKING_LEVEL: str = "MINIMAL"

#: Strict prohibition on silent Gemini model fallback (Pro / Flash-Lite / etc.).
ALLOW_GEMINI_MODEL_FALLBACK: bool = False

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

#: Default timeout in seconds for Gemini video analysis (Turn 1 / Turn 1b).
#: Allows Gemini sufficient time (5 minutes / 300.0s) to inspect video metadata,
#: retrieve external YouTube transcripts, and construct a detailed creative brief.
DEFAULT_GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS: float = 300.0

#: Configurable timeout in seconds for Gemini video analysis.
GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_VIDEO_ANALYSIS_TIMEOUT_SECONDS", "300.0")
)

#: Default threshold in seconds to detect Gemini Google Search grounding stall during Turn 1 video analysis.
#: If Gemini remains in "Searching the web" with zero substantive text continuously for >= 45.0s,
#: it indicates YouTube transcript extraction failed and web search is hanging.
DEFAULT_GEMINI_SEARCH_STALL_THRESHOLD_SECONDS: float = 45.0

#: Configurable threshold in seconds to detect Gemini Google Search grounding stall.
GEMINI_SEARCH_STALL_THRESHOLD_SECONDS: float = float(
    os.getenv("TAI_GEMINI_SEARCH_STALL_THRESHOLD_SECONDS")
    or os.getenv("GEMINI_SEARCH_STALL_THRESHOLD_SECONDS", "45.0")
)

#: Default timeout in seconds for Gemini metadata fallback prompt (Step 3).
#: Allows Gemini sufficient time (60.0s) to synthesize creative brief from video title & description.
DEFAULT_GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS: float = 60.0

#: Configurable timeout in seconds for Gemini metadata fallback prompt.
GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_METADATA_FALLBACK_TIMEOUT_SECONDS", "60.0")
)

#: Default stall threshold in seconds for metadata fallback (30.0s).
DEFAULT_GEMINI_METADATA_FALLBACK_STALL_SECONDS: float = 30.0

#: Configurable stall threshold in seconds for metadata fallback.
GEMINI_METADATA_FALLBACK_STALL_SECONDS: float = float(
    os.getenv("TAI_GEMINI_METADATA_FALLBACK_STALL_SECONDS")
    or os.getenv("GEMINI_METADATA_FALLBACK_STALL_SECONDS", "30.0")
)

#: Default timeout in seconds for uploading source thumbnail to Gemini Web.
DEFAULT_GEMINI_THUMBNAIL_UPLOAD_TIMEOUT_SECONDS: float = 30.0

#: Configurable timeout in seconds for uploading source thumbnail.
GEMINI_THUMBNAIL_UPLOAD_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_THUMBNAIL_UPLOAD_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_THUMBNAIL_UPLOAD_TIMEOUT_SECONDS", "30.0")
)

#: Default timeout in seconds for submitting single-pass redesign prompt.
DEFAULT_GEMINI_REDESIGN_SUBMIT_TIMEOUT_SECONDS: float = 30.0

#: Configurable timeout in seconds for submitting single-pass redesign prompt.
GEMINI_REDESIGN_SUBMIT_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_REDESIGN_SUBMIT_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_REDESIGN_SUBMIT_TIMEOUT_SECONDS", "30.0")
)

#: Default timeout in seconds for extracting generated image from Gemini Web DOM.
DEFAULT_GEMINI_IMAGE_EXTRACTION_TIMEOUT_SECONDS: float = 30.0

#: Configurable timeout in seconds for extracting generated image.
GEMINI_IMAGE_EXTRACTION_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_IMAGE_EXTRACTION_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_IMAGE_EXTRACTION_TIMEOUT_SECONDS", "30.0")
)

#: Default timeout in seconds for generated thumbnail technical validation.
DEFAULT_GEMINI_OUTPUT_VALIDATION_TIMEOUT_SECONDS: float = 15.0

#: Configurable timeout in seconds for generated thumbnail validation.
GEMINI_OUTPUT_VALIDATION_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_OUTPUT_VALIDATION_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_OUTPUT_VALIDATION_TIMEOUT_SECONDS", "15.0")
)

#: Maximum seconds to wait for Gemini image generation to complete (Hard Safety Timeout: 300.0s / 5.0 minutes).
GEMINI_GENERATION_TIMEOUT_SECONDS: float = float(
    os.getenv("TAI_GEMINI_GENERATION_TIMEOUT_SECONDS")
    or os.getenv("GEMINI_GENERATION_TIMEOUT_SECONDS", "300.0")
)
GEMINI_ACTIVE_GENERATION_GRACE_SECONDS = 60.0

#: Inter-worker prompt submission stagger configuration (range: 2.0 to 5.0 seconds, default: 3.0s).
DEFAULT_SUBMISSION_STAGGER_SECONDS: float = 3.0
MIN_SUBMISSION_STAGGER_SECONDS: float = 2.0
MAX_SUBMISSION_STAGGER_SECONDS: float = 5.0
SUBMISSION_STAGGER_SECONDS: float = float(
    os.getenv("TAI_SUBMISSION_STAGGER_SECONDS", str(DEFAULT_SUBMISSION_STAGGER_SECONDS))
)

#: Maximum seconds for fast account health preflight probe.
GEMINI_ACCOUNT_PREFLIGHT_TIMEOUT_SECONDS: float = 5.0

#: Minimum acceptable byte size for generated thumbnail PNG.
MIN_GENERATED_IMAGE_SIZE_BYTES: int = 10_000

#: Maximum retry attempts for transient Gemini image generation failures (Default 0 for strict single-submission).
GEMINI_MAX_RETRIES: int = int(
    os.getenv("TAI_GEMINI_MAX_RETRIES")
    or os.getenv("GEMINI_MAX_RETRIES", "0")
)

#: Recovery delay in seconds between Gemini generation retry attempts.
GEMINI_RETRY_DELAY_SECONDS: float = 3.0

#: Whether to automatically minimize the Chrome browser window on Windows during automation.
GEMINI_MINIMIZE_WINDOW: bool = False

#: Dedicated Windows Virtual Desktop number for all TAI browser automation (Default: Desktop 1 / Normal interactive desktop).
TAI_DEDICATED_VIRTUAL_DESKTOP: int = 1

#: Whether TAI dedicated Windows Virtual Desktop management is enabled (Permanently False — TAI does not manage or control Windows virtual desktops).
TAI_VIRTUAL_DESKTOP_ENABLED: bool = False

# ---------------------------------------------------------------------------
# Hybrid H Remediation Feature Flags (Stage 3 & Transport Controls)
# ---------------------------------------------------------------------------

#: Enable structured spatial staging for multi-human scenes (N >= 3) in Stage 3 prompt compiler.
ENABLE_STRUCTURED_SPATIAL_SLOTS: bool = True

#: Enable zero-human explicit layout directive for graphic/object scenes (N == 0) in Stage 3 prompt compiler.
ENABLE_ZERO_HUMAN_STAGING: bool = True

#: Enable provider-safe title representation at provider dispatch time to avoid keyword refusals.
ENABLE_PROVIDER_SAFE_REPRESENTATION: bool = True


# ---------------------------------------------------------------------------
# Gemini Multi-Account Worker Pool Concurrency Configuration (4 Accounts × 1 Worker)
# ---------------------------------------------------------------------------

#: Concurrency mode: "pool" (default worker pool) or "single" (emergency fallback).
GEMINI_CONCURRENCY_MODE: str = os.getenv("GEMINI_CONCURRENCY_MODE", "pool").strip().lower()

#: Maximum concurrent worker tabs for Gemini Account 1 (Profile 1). Strict ceiling: 1.
GEMINI_ACCOUNT_1_MAX_WORKERS: int = int(os.getenv("GEMINI_ACCOUNT_1_MAX_WORKERS", "1"))

#: Maximum concurrent worker tabs for Gemini Account 2 (Profile 2). Strict ceiling: 1.
GEMINI_ACCOUNT_2_MAX_WORKERS: int = int(os.getenv("GEMINI_ACCOUNT_2_MAX_WORKERS", "1"))

#: Maximum concurrent worker tabs for Gemini Account 3 (Profile 3). Strict ceiling: 1.
GEMINI_ACCOUNT_3_MAX_WORKERS: int = int(os.getenv("GEMINI_ACCOUNT_3_MAX_WORKERS", "1"))

#: Maximum concurrent worker tabs for Gemini Account 4 (Profile 4). Strict ceiling: 1.
GEMINI_ACCOUNT_4_MAX_WORKERS: int = int(os.getenv("GEMINI_ACCOUNT_4_MAX_WORKERS", "1"))

#: Global safety limit for maximum total concurrent Gemini generation workers across all accounts (Strict: 4).
GEMINI_MAX_TOTAL_CONCURRENCY: int = int(os.getenv("GEMINI_MAX_TOTAL_CONCURRENCY", "4"))

#: Maximum concurrent multi-tab jobs running simultaneously (Strict: 4).
GEMINI_MAX_CONCURRENT_JOBS: int = int(os.getenv("GEMINI_MAX_CONCURRENT_JOBS", "4"))

#: Number of worker tabs per account (Strict: 1).
GEMINI_TABS_PER_ACCOUNT: int = int(os.getenv("GEMINI_TABS_PER_ACCOUNT", "1"))

#: Controlled maximum concurrent watermark removal processes (Default: 4).
GEMINI_MAX_CONCURRENT_WATERMARK_JOBS: int = int(os.getenv("GEMINI_MAX_CONCURRENT_WATERMARK_JOBS", "4"))

#: Minimum healthy Gemini accounts required for full pipeline generation readiness gate (Strict default: 4).
GEMINI_MIN_HEALTHY_ACCOUNTS: int = int(os.getenv("GEMINI_MIN_HEALTHY_ACCOUNTS", os.getenv("GEMINI_REQUIRED_HEALTHY_ACCOUNTS", "4")))


# ---------------------------------------------------------------------------
# Phase 2 — Real Source Asset Extraction & Preservation Configuration
# ---------------------------------------------------------------------------

#: Directory where extracted source assets and manifests are stored.
DEFAULT_EXTRACTED_ASSETS_DIR: Path = PROJECT_ROOT / "data" / "extracted_assets"

#: Bundled local CV model asset directory.
DEFAULT_MODELS_DIR: Path = PROJECT_ROOT / "models"

#: Default directory for local EasyOCR model checkpoints.
DEFAULT_EASYOCR_MODEL_DIR: Path = DEFAULT_MODELS_DIR / "easyocr"

#: Default local YOLO detector checkpoint path.
DEFAULT_YOLO_MODEL_PATH: Path = PROJECT_ROOT / "yolov8n.pt"

#: Log file used by Phase 2 Source Asset Extraction.
ASSET_EXTRACTION_LOG_PATH: Path = LOG_DIR / "asset_extraction.log"

#: Minimum bounding box dimension in pixels for an extracted asset.
MIN_ASSET_DIMENSION_PX: int = 15

#: Minimum detection confidence threshold.
DETECTION_CONFIDENCE_THRESHOLD: float = 0.25


# ---------------------------------------------------------------------------
# Phase 5.8.8 — ChatGPT Web Fallback Configuration
# ---------------------------------------------------------------------------

#: Persistent browser profile directory for ChatGPT Web automation fallback.
DEFAULT_CHATGPT_BROWSER_PROFILE_DIR: Path = DEFAULT_BROWSER_PROFILES_DIR / "chatgpt_default"

#: Directory for storing ChatGPT automation debug artifacts.
DEFAULT_CHATGPT_DEBUG_DIR: Path = PROJECT_ROOT / "data" / "chatgpt_automation_debug"

#: ChatGPT Web App target URL.
CHATGPT_WEB_URL: str = "https://chatgpt.com/"

#: Maximum seconds to wait for ChatGPT image generation to complete.
CHATGPT_GENERATION_TIMEOUT_SECONDS: float = 180.0

#: Global concurrency bound for ChatGPT generations (Strict ceiling: 1).
MAX_CONCURRENT_CHATGPT_GENERATIONS: int = 1
CHATGPT_SEMAPHORE: threading.Semaphore = threading.Semaphore(MAX_CONCURRENT_CHATGPT_GENERATIONS)

#: Log file used by ChatGPT Web automation.
CHATGPT_AUTOMATION_LOG_PATH: Path = LOG_DIR / "chatgpt_browser_automation.log"

#: Fallback provider selection: "none" (default: automatic fallback disabled) or manual override
TAI_IMAGE_FALLBACK_PROVIDER: str = os.getenv("TAI_IMAGE_FALLBACK_PROVIDER", "none").lower()
ENABLE_CHATGPT_FALLBACK: bool = False
OPENAI_IMAGE_MODEL: str = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2")
OPENAI_IMAGE_SIZE: str = os.getenv("OPENAI_IMAGE_SIZE", "1536x1024")
OPENAI_IMAGE_QUALITY: str = os.getenv("OPENAI_IMAGE_QUALITY", "high")
OPENAI_IMAGE_OUTPUT_FORMAT: str = os.getenv("OPENAI_IMAGE_OUTPUT_FORMAT", "png")
OPENAI_IMAGE_TIMEOUT_SECONDS: float = float(os.getenv("OPENAI_IMAGE_TIMEOUT_SECONDS", "180.0"))


# ---------------------------------------------------------------------------
# Phase 4 — Post-Generation Thumbnail Quality & Fidelity QA Configuration
# ---------------------------------------------------------------------------

#: Directory where QA reports and visualizations are stored.
DEFAULT_QA_DIR: Path = PROJECT_ROOT / "data" / "qa"

_CANONICAL_PRODUCTION_QA_DIR: Path = DEFAULT_QA_DIR
_PYTEST_QA_SESSION_NONCE: str = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"


def _get_pytest_isolated_qa_root() -> Path:
    """Return a deterministic per-test isolated QA root under the system temp directory."""
    pytest_node = os.environ.get("PYTEST_CURRENT_TEST", "")
    node_key = pytest_node.split(" ")[0].encode("utf-8") if pytest_node else b"default"
    digest = hashlib.sha256(node_key).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / "tai_pytest_qa_cache" / _PYTEST_QA_SESSION_NONCE / digest


def resolve_runtime_qa_dir(
    qa_dir: Optional[Union[str, Path]] = None,
    *,
    video_id: Optional[str] = None,
    includes_video_subdir: bool = False,
) -> Path:
    """
    Resolve QA working directory safely.

    In production runs (`PYTEST_CURRENT_TEST` unset), preserves exact DEFAULT_QA_DIR behavior.
    Under pytest execution, routes omitted/`None` or canonical production `data/qa` paths to
    an isolated temporary per-test workspace so tests never write into real `data/qa/` ledgers,
    while honoring explicit isolated directories (e.g. `tmp_path`).
    """
    clean_vid = str(video_id).strip() if video_id else None
    canon_root = _CANONICAL_PRODUCTION_QA_DIR.resolve()
    pytest_node = os.environ.get("PYTEST_CURRENT_TEST")

    if pytest_node:
        points_to_prod = False
        if qa_dir is None:
            points_to_prod = True
        else:
            try:
                resolved = Path(qa_dir).resolve()
                points_to_prod = resolved == canon_root or canon_root in resolved.parents
            except Exception:
                points_to_prod = False
        if points_to_prod:
            iso_root = _get_pytest_isolated_qa_root()
            return (iso_root / clean_vid) if clean_vid else iso_root

    base = Path(qa_dir).resolve() if qa_dir is not None else DEFAULT_QA_DIR
    if clean_vid and not includes_video_subdir:
        return base / clean_vid
    return base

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
# Font Asset & Typography Configuration
# ---------------------------------------------------------------------------

#: Directory where bundled repository font assets are stored.
DEFAULT_FONTS_DIR: Path = PROJECT_ROOT / "assets" / "fonts"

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

#: Generation Architecture & Engine Selection
PRODUCTION_ENGINE_P4_BPM_V2: str = "P4_BPM_V2"
PRODUCTION_ENGINE_P5_RECREATION: str = "P5_RECREATION"

#: Dedicated Gemini Images Settings
DEFAULT_GENERATION_QUALITY: str = "Neon High"
GEMINI_MASTER_PROMPT_VERSION: str = "GEMINI_MASTER_CREATIVE_PROMPT_V1"
GEMINI_IMAGES_URL: str = "https://gemini.google.com/images"

#: P5 Input Strategies
P5_STRATEGY_REFERENCE_CHIPS: str = "REFERENCE_CHIPS"
P5_STRATEGY_SINGLE_ORIGINAL: str = "SINGLE_ORIGINAL"

#: Active P5 input strategy: SINGLE_ORIGINAL is the authoritative production default!
P5_INPUT_STRATEGY: str = os.getenv("P5_INPUT_STRATEGY", P5_STRATEGY_SINGLE_ORIGINAL).strip().upper()


def is_p5_single_original_mode() -> bool:
    """Returns True if the SINGLE_ORIGINAL thumbnail input strategy is active (production default)."""
    return os.getenv("P5_INPUT_STRATEGY", P5_INPUT_STRATEGY).strip().upper() != P5_STRATEGY_REFERENCE_CHIPS

#: Active primary thumbnail generation engine for production.
#: P5 Creative Recreation Engine is the authoritative production engine.
ACTIVE_GENERATION_ENGINE: str = os.getenv("TAI_GENERATION_ENGINE", PRODUCTION_ENGINE_P5_RECREATION).strip().upper()


def is_p5_active() -> bool:
    """Returns True if the P5 Creative Recreation Engine is the active production engine."""
    return ACTIVE_GENERATION_ENGINE == PRODUCTION_ENGINE_P5_RECREATION


def is_p4_active() -> bool:
    """Returns True if legacy P4_BPM_V2 is explicitly configured as active."""
    return ACTIVE_GENERATION_ENGINE == PRODUCTION_ENGINE_P4_BPM_V2


def assert_no_p4_fallback() -> None:
    """
    Enforces the architectural invariant preventing accidental fallback to P4_BPM_V2.
    Raises RuntimeError if P4 execution is attempted while P5 is active.
    """
    if is_p5_active():
        raise RuntimeError(
            "CRITICAL ARCHITECTURAL VIOLATION: Accidental fallback to legacy P4_BPM_V2 "
            "is strictly blocked. The P5 Creative Recreation Engine is the active "
            "production engine. Route generation exclusively through modules.p5_generation_engine."
        )


#: Active thumbnail generation execution engine version ("v1" or "v2").
TAI_GENERATION_ENGINE_VERSION: str = os.getenv("TAI_GENERATION_ENGINE_VERSION", "v2").lower()

#: Maximum concurrent image generation jobs.
MAX_CONCURRENT_IMAGE_GENERATIONS: int = int(os.getenv("MAX_CONCURRENT_IMAGE_GENERATIONS", "4"))

#: Default worker count for GeminiPool (4 concurrent image generation workers across 4 accounts).
DEFAULT_GEMINI_WORKERS: int = int(os.getenv("TAI_GEMINI_WORKERS", str(MAX_CONCURRENT_IMAGE_GENERATIONS)))

#: Default worker count for OutreachPool (N.7/N.8/N.9 compositing & drafts).
DEFAULT_OUTREACH_WORKERS: int = int(os.getenv("TAI_OUTREACH_WORKERS", "4"))

#: Bounded concurrent worker count for Creator Email Research (default: 12 concurrent workers).
EMAIL_RESEARCH_WORKERS: int = int(os.getenv("EMAIL_RESEARCH_WORKERS", os.getenv("TAI_EMAIL_RESEARCH_WORKERS", "12")))

#: Bounded queue maximum capacities for stage backpressure.
FETCH_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_FETCH_QUEUE_MAX_SIZE", "10"))
VISION_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_VISION_QUEUE_MAX_SIZE", "5"))
GEMINI_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_GEMINI_QUEUE_MAX_SIZE", "16"))
OUTREACH_QUEUE_MAX_SIZE: int = int(os.getenv("TAI_OUTREACH_QUEUE_MAX_SIZE", "10"))

#: Global semaphore limiting concurrent Qwen/Ollama inference requests to protect GPU VRAM.
QWEN_OLLAMA_SEMAPHORE: threading.Semaphore = threading.Semaphore(DEFAULT_QWEN_CONCURRENCY)


class QwenLoadTelemetryTracker:
    """Thread-safe telemetry tracker for Qwen/Ollama inference load and concurrency."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active_inferences: int = 0
        self.peak_concurrency: int = 0
        self.total_requests: int = 0
        self.total_completed: int = 0
        self.total_failed: int = 0

    def on_request_start(self, caller_id: str, video_id: str = "") -> float:
        import time
        from loguru import logger
        logger.info(
            f"[TAI][QWEN][LOAD] request_queued caller={caller_id} video_id={video_id}"
        )
        return time.perf_counter()

    def on_semaphore_acquired(self, t_wait_start: float, caller_id: str, video_id: str = "") -> float:
        import time
        from loguru import logger
        wait_time = time.perf_counter() - t_wait_start
        with self._lock:
            self.active_inferences += 1
            self.total_requests += 1
            if self.active_inferences > self.peak_concurrency:
                self.peak_concurrency = self.active_inferences
            current_active = self.active_inferences
            peak = self.peak_concurrency

        logger.info(
            f"[TAI][QWEN][LOAD] semaphore_acquired wait_time={wait_time:.3f}s active={current_active} max=1 peak={peak} caller={caller_id} video_id={video_id}"
        )
        return time.perf_counter()

    def on_request_complete(self, t_infer_start: float, caller_id: str, video_id: str = "") -> float:
        import time
        from loguru import logger
        duration = time.perf_counter() - t_infer_start
        with self._lock:
            self.active_inferences = max(0, self.active_inferences - 1)
            self.total_completed += 1
            current_active = self.active_inferences

        logger.info(
            f"[TAI][QWEN][LOAD] request_completed duration={duration:.3f}s active={current_active} max=1 caller={caller_id} video_id={video_id}"
        )
        return duration

    def on_request_failed(self, t_infer_start: float, error: Any, caller_id: str, video_id: str = "") -> float:
        import time
        from loguru import logger
        duration = time.perf_counter() - t_infer_start
        with self._lock:
            self.active_inferences = max(0, self.active_inferences - 1)
            self.total_failed += 1
            current_active = self.active_inferences

        logger.warning(
            f"[TAI][QWEN][LOAD] request_failed duration={duration:.3f}s error='{error}' active={current_active} max=1 caller={caller_id} video_id={video_id}"
        )
        return duration


GLOBAL_QWEN_LOAD_TRACKER: QwenLoadTelemetryTracker = QwenLoadTelemetryTracker()


from contextlib import contextmanager
from typing import Generator


@contextmanager
def qwen_inference_slot(caller_id: str = "qwen", video_id: str = "") -> Generator[None, None, None]:
    """
    Context manager that acquires the global Qwen/Ollama VRAM semaphore (capacity 1)
    and records lightweight thermal/load safety telemetry.
    """
    t_wait_start = GLOBAL_QWEN_LOAD_TRACKER.on_request_start(caller_id=caller_id, video_id=video_id)
    with QWEN_OLLAMA_SEMAPHORE:
        t_infer_start = GLOBAL_QWEN_LOAD_TRACKER.on_semaphore_acquired(
            t_wait_start=t_wait_start,
            caller_id=caller_id,
            video_id=video_id,
        )
        try:
            yield
            GLOBAL_QWEN_LOAD_TRACKER.on_request_complete(
                t_infer_start=t_infer_start,
                caller_id=caller_id,
                video_id=video_id,
            )
        except Exception as exc:
            GLOBAL_QWEN_LOAD_TRACKER.on_request_failed(
                t_infer_start=t_infer_start,
                error=exc,
                caller_id=caller_id,
                video_id=video_id,
            )
            raise




# ---------------------------------------------------------------------------
# Phase N.10.8 — Email Draft Provider Configuration
# ---------------------------------------------------------------------------

#: Active Email Draft Provider strategy ("titan" or "gmail"). Default: "titan".
EMAIL_PROVIDER: str = os.getenv("TAI_EMAIL_PROVIDER", os.getenv("EMAIL_PROVIDER", "titan")).lower()

#: Titan Email IMAP account configuration.
TITAN_EMAIL: str = os.getenv("TITAN_EMAIL", "afsar@aithumbnailstudio.in")
TITAN_IMAP_HOST: str = os.getenv("TITAN_IMAP_HOST", "imap.titan.email")
TITAN_IMAP_PORT: int = int(os.getenv("TITAN_IMAP_PORT", "993"))
COMMON_OUTREACH_DRAFT_FOLDER: str = os.getenv("COMMON_OUTREACH_DRAFT_FOLDER", os.getenv("TITAN_DRAFTS_FOLDER", "Drafts"))
TITAN_DRAFTS_FOLDER: str = COMMON_OUTREACH_DRAFT_FOLDER
TITAN_DRAFTS_INDIAN_FOLDER: str = COMMON_OUTREACH_DRAFT_FOLDER
TITAN_DRAFTS_INTL_FOLDER: str = COMMON_OUTREACH_DRAFT_FOLDER
TITAN_DRAFTS_REVIEW_FOLDER: str = COMMON_OUTREACH_DRAFT_FOLDER
TITAN_SOCKET_TIMEOUT: int = int(os.getenv("TITAN_SOCKET_TIMEOUT", "60"))
TITAN_MAX_RETRIES: int = int(os.getenv("TITAN_MAX_RETRIES", "3"))
TITAN_RETRY_BACKOFF_SECONDS: float = float(os.getenv("TITAN_RETRY_BACKOFF_SECONDS", "1.0"))

#: Persistent Titan Email Accounts Registry and Vault paths
TITAN_ACCOUNTS_REGISTRY_PATH: Path = PROJECT_ROOT / "data" / "credentials" / "titan_accounts.json"
TITAN_CREDENTIALS_VAULT_PATH: Path = PROJECT_ROOT / "data" / "credentials" / ".titan_vault.json"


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

#: Backward-compatible alias pointing to Module 0B email research profile.
MODULE0B_BROWSER_PROFILE_DIR: Path = MODULE0B_EMAIL_RESEARCH_PROFILE_DIR

#: Dedicated persistent browser profile directory for Email Source Navigation & Highlighting.
EMAIL_SOURCE_VIEWER_PROFILE_DIR: Path = PROJECT_ROOT / "data" / "browser_profiles" / "email_source_viewer"

#: Whether Email Source Viewer runs in headless mode (default: False for headed operator viewing).
EMAIL_SOURCE_VIEWER_HEADLESS: bool = os.getenv("TAI_EMAIL_SOURCE_VIEWER_HEADLESS", "false").lower() in ("true", "1", "yes")

#: Persistent JSON file path for Module 0B selected candidates state across process restarts.
MODULE0B_SELECTION_STATE_PATH: Path = PROJECT_ROOT / "data" / "module_0b_selections.json"

#: Configurable confirmation grace window in seconds for Module 0B creator selections before admission to Email Research.
MODULE_0B_CONFIRMATION_SECONDS: float = float(
    os.getenv("MODULE_0B_CONFIRMATION_SECONDS", os.getenv("TAI_MODULE_0B_CONFIRMATION_SECONDS", os.getenv("TAI_DEBOUNCE_INTERVAL", "15.0")))
)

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

# ------------------------------------------------------------------------------
# GEMINI WATERMARK REMOVER CONFIGURATION
# ------------------------------------------------------------------------------
#: npm package and version for Gemini watermark removal.
WATERMARK_REMOVER_PACKAGE: str = "@pilio/gemini-watermark-remover"
WATERMARK_REMOVER_VERSION: str = "1.0.43"

#: Whether automated Gemini watermark removal is active.
GEMINI_WATERMARK_REMOVER_ENABLED: bool = os.getenv("GEMINI_WATERMARK_REMOVER_ENABLED", "true").lower() in ("true", "1", "yes")

#: CLI command template for @pilio/gemini-watermark-remover.
GEMINI_WATERMARK_REMOVER_COMMAND: str = os.getenv(
    "GEMINI_WATERMARK_REMOVER_COMMAND",
    f"npx --yes {WATERMARK_REMOVER_PACKAGE}@{WATERMARK_REMOVER_VERSION} remove",
)

# ------------------------------------------------------------------------------
# MULTI-PROVIDER AI PROMPT GENERATION CONFIGURATION (Groq Primary + Fallbacks)
# ------------------------------------------------------------------------------

#: Groq API Key for Primary Vision Analysis (TAI_GROQ_API_KEY or GROQ_API_KEY).
GROQ_API_KEY: str = (os.getenv("TAI_GROQ_API_KEY") or os.getenv("GROQ_API_KEY", "")).strip()

#: Groq Vision Model for AI analysis & prompt generation.
GROQ_PROMPT_MODEL: str = os.getenv("GROQ_PROMPT_MODEL", "qwen/qwen3.6-27b").strip()

#: Bounded timeout in seconds for Groq API analysis requests.
GROQ_API_TIMEOUT: float = float(os.getenv("GROQ_API_TIMEOUT", "35.0"))

#: Maximum retry attempts for transient Groq API failures before failing over to OpenRouter.
GROQ_API_RETRIES: int = int(os.getenv("GROQ_API_RETRIES", "2"))

#: Groq Tokens Per Minute (TPM) limit on free tier.
GROQ_TPM_LIMIT: int = int(os.getenv("GROQ_TPM_LIMIT", "8000"))

#: Groq Requests Per Minute (RPM) limit on free tier.
GROQ_RPM_LIMIT: int = int(os.getenv("GROQ_RPM_LIMIT", "30"))

#: Groq Message Model for personalized outreach (N.8).
GROQ_MESSAGE_MODEL: str = (
    os.getenv("TAI_GROQ_MESSAGE_MODEL")
    or os.getenv("GROQ_MESSAGE_MODEL")
    or "llama-3.1-8b-instant"
).strip()

#: Minimum interval in seconds between Groq API requests.
GROQ_MIN_REQUEST_INTERVAL_SECONDS: float = float(
    os.getenv("GROQ_MIN_REQUEST_INTERVAL_SECONDS", "1.0")
)

#: OpenRouter API Key for Secondary Fallback (TAI_OPENROUTER_API_KEY or OPENROUTER_API_KEY).
OPENROUTER_API_KEY: str = (os.getenv("TAI_OPENROUTER_API_KEY") or os.getenv("OPENROUTER_API_KEY", "")).strip()

#: OpenRouter Vision Model for Secondary Fallback.
OPENROUTER_PROMPT_MODEL: str = os.getenv("OPENROUTER_PROMPT_MODEL", "dots-studio/dots-3-note-preview:free").strip()

#: Bounded timeout in seconds for OpenRouter API requests.
OPENROUTER_API_TIMEOUT: float = float(os.getenv("OPENROUTER_API_TIMEOUT", "45.0"))

#: Cloudflare Workers AI Token for Tertiary Fallback.
CLOUDFLARE_API_TOKEN: str = (os.getenv("TAI_CLOUDFLARE_API_TOKEN") or os.getenv("CLOUDFLARE_API_TOKEN", "")).strip()

#: Cloudflare Account ID for Tertiary Fallback.
CLOUDFLARE_ACCOUNT_ID: str = (os.getenv("TAI_CLOUDFLARE_ACCOUNT_ID") or os.getenv("CLOUDFLARE_ACCOUNT_ID", "")).strip()

#: Cloudflare Vision Model for Tertiary Fallback.
CLOUDFLARE_PROMPT_MODEL: str = os.getenv("CLOUDFLARE_PROMPT_MODEL", "@cf/meta/llama-3.2-11b-vision-instruct").strip()

# ------------------------------------------------------------------------------
# GEMINI DAILY QUOTA TRACKING (Shared In-Memory Observability)
# ------------------------------------------------------------------------------
_GEMINI_DAILY_QUOTA_EXHAUSTED: bool = False


def is_gemini_daily_quota_exhausted() -> bool:
    """Return whether Gemini API daily free-tier quota is currently exhausted."""
    global _GEMINI_DAILY_QUOTA_EXHAUSTED
    return _GEMINI_DAILY_QUOTA_EXHAUSTED


def set_gemini_daily_quota_exhausted(val: bool = True) -> None:
    """Set Gemini API daily quota exhaustion state."""
    global _GEMINI_DAILY_QUOTA_EXHAUSTED
    _GEMINI_DAILY_QUOTA_EXHAUSTED = val
    if val:
        logger.warning("[TAI][GEMINI_API] Marked Gemini API daily free-tier quota as EXHAUSTED across process.")

# ------------------------------------------------------------------------------
# AI ANALYSIS PROVIDER CONFIGURATION (Gemini API Auxiliary + Ollama/Qwen Fallback)
# ------------------------------------------------------------------------------

#: Gemini API key for AI analysis stage (TAI_GEMINI_API_KEY or GEMINI_API_KEY).
GEMINI_API_KEY: str = (os.getenv("TAI_GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY", "")).strip()

#: Gemini model for AI analysis & prompt generation (TAI_GEMINI_PROMPT_MODEL, GEMINI_ANALYSIS_MODEL, or GEMINI_PROMPT_MODEL).
GEMINI_ANALYSIS_MODEL: str = (
    os.getenv("TAI_GEMINI_PROMPT_MODEL")
    or os.getenv("GEMINI_ANALYSIS_MODEL")
    or os.getenv("GEMINI_PROMPT_MODEL")
    or "gemini-3.5-flash"
).strip()

#: Bounded timeout in seconds for remote Gemini API analysis requests.
GEMINI_ANALYSIS_TIMEOUT: float = float(
    os.getenv("TAI_GEMINI_TIMEOUT")
    or os.getenv("GEMINI_ANALYSIS_TIMEOUT", "60.0")
)

#: Maximum retry attempts for transient Gemini API failures before failing over to Qwen.
GEMINI_ANALYSIS_RETRIES: int = int(
    os.getenv("TAI_GEMINI_RETRIES")
    or os.getenv("GEMINI_ANALYSIS_RETRIES", "2")
)

#: Primary AI Analysis Provider strategy ("groq", "gemini_api", or "ollama_qwen").
AI_ANALYSIS_PRIMARY_PROVIDER: str = os.getenv(
    "AI_ANALYSIS_PRIMARY_PROVIDER",
    "groq" if bool(os.getenv("GROQ_API_KEY")) else "gemini_api"
).strip().lower()

#: Fallback AI Analysis Provider strategy ("openrouter", "cloudflare", "gemini_api", "ollama_qwen", or "none").
AI_ANALYSIS_FALLBACK_PROVIDER: str = os.getenv("AI_ANALYSIS_FALLBACK_PROVIDER", "openrouter").strip().lower()

#: Ollama Qwen model alias.
OLLAMA_QWEN_MODEL: str = os.getenv("OLLAMA_QWEN_MODEL", QWEN_MODEL_NAME).strip()

#: Minimum interval in seconds between Gemini API requests across all workers (targets ~14 RPM to strictly stay below the 15 RPM free-tier limit).
GEMINI_API_MIN_REQUEST_INTERVAL_SECONDS: float = float(
    os.getenv("GEMINI_API_MIN_REQUEST_INTERVAL_SECONDS", "4.28")
)

#: Whether local Qwen/Ollama fallback inference is enabled. Set to False on CPU-only/low-spec machines.
LOCAL_QWEN_ENABLED: bool = os.getenv("LOCAL_QWEN_ENABLED", "false").strip().lower() in ("true", "1", "yes")

# ------------------------------------------------------------------------------
# N.8 PERSONALIZED OUTREACH MESSAGE CONFIGURATION
# ------------------------------------------------------------------------------
#: Gemini model for personalized outreach message generation.
GEMINI_MESSAGE_MODEL: str = (
    os.getenv("TAI_GEMINI_MESSAGE_MODEL")
    or os.getenv("TAI_GEMINI_PROMPT_MODEL")
    or GEMINI_ANALYSIS_MODEL
    or "gemini-3.5-flash"
).strip()

#: Connection timeout in seconds for remote Gemini API personalized outreach requests.
GEMINI_MESSAGE_CONNECT_TIMEOUT: float = float(
    os.getenv("TAI_GEMINI_MESSAGE_CONNECT_TIMEOUT", "10.0")
)

#: Read/inference timeout in seconds for remote Gemini API personalized outreach requests.
GEMINI_MESSAGE_READ_TIMEOUT: float = float(
    os.getenv("TAI_GEMINI_MESSAGE_READ_TIMEOUT", "45.0")
)

#: Maximum retry attempts for transient Gemini API failures in N.8 before falling back to Qwen.
GEMINI_MESSAGE_MAX_ATTEMPTS: int = int(
    os.getenv("TAI_GEMINI_MESSAGE_MAX_ATTEMPTS", "2")
)

#: Connection timeout in seconds for local Ollama HTTP requests in N.8.
OLLAMA_MESSAGE_CONNECT_TIMEOUT: float = float(
    os.getenv("TAI_OLLAMA_MESSAGE_CONNECT_TIMEOUT", "5.0")
)

#: Inference/read timeout in seconds for local Ollama/Qwen in N.8 (allows for model load/VRAM transfer).
OLLAMA_MESSAGE_READ_TIMEOUT: float = float(
    os.getenv("TAI_OLLAMA_MESSAGE_READ_TIMEOUT", "60.0")
)

#: Maximum retry attempts for transient Ollama failures before falling back to deterministic template.
OLLAMA_MESSAGE_MAX_ATTEMPTS: int = int(
    os.getenv("TAI_OLLAMA_MESSAGE_MAX_ATTEMPTS", "1")
)


# ==============================================================================
# GLOBAL GEMINI API RATE LIMITER (Thread-Safe Centralized Pacer)
# ==============================================================================

class GeminiApiRateLimiter:
    """
    Centralized, thread-safe rate limiter and request pacer for Google Gemini API.
    Prevents concurrent VisionPool workers and retries from exceeding the 15 RPM free-tier threshold.
    Supports dependency-injected clock and sleep functions for deterministic testing.
    """

    def __init__(
        self,
        min_interval_seconds: float = GEMINI_API_MIN_REQUEST_INTERVAL_SECONDS,
        time_fn: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ):
        self.min_interval_seconds = max(0.01, min_interval_seconds)
        self._lock = threading.Lock()
        self._last_request_time: float = 0.0
        self._total_requests_admitted: int = 0
        self._total_wait_seconds: float = 0.0
        self._time_fn = time_fn or time.time
        self._sleep_fn = sleep_fn or time.sleep

    def acquire(
        self,
        caller_id: str = "unknown",
        video_id: Optional[str] = None,
        attempt: int = 1,
    ) -> float:
        """
        Admit a request through the rate limiter.
        Returns the duration (seconds) waited before admission.
        """
        with self._lock:
            now = self._time_fn()
            elapsed = now - self._last_request_time
            wait_time = 0.0

            if self._last_request_time > 0 and elapsed < self.min_interval_seconds:
                wait_time = self.min_interval_seconds - elapsed
                self._sleep_fn(wait_time)
                now = self._time_fn()

            self._last_request_time = now
            self._total_requests_admitted += 1
            self._total_wait_seconds += wait_time

            logger.info(
                f"[TAI][GEMINI_API][PACER] request_admitted caller={caller_id} video_id={video_id or 'none'} "
                f"attempt={attempt} wait_time={wait_time:.3f}s total_admitted={self._total_requests_admitted}"
            )
            return wait_time

    def get_stats(self) -> Dict[str, Any]:
        """Return rate limiter operational telemetry."""
        with self._lock:
            return {
                "min_interval_seconds": self.min_interval_seconds,
                "total_requests_admitted": self._total_requests_admitted,
                "total_wait_seconds": round(self._total_wait_seconds, 4),
                "last_request_time": self._last_request_time,
            }

    def reset(self) -> None:
        """Reset limiter state (primarily for test isolation)."""
        with self._lock:
            self._last_request_time = 0.0
            self._total_requests_admitted = 0
            self._total_wait_seconds = 0.0


_GLOBAL_GEMINI_API_PACER: Optional[GeminiApiRateLimiter] = None


def get_global_gemini_api_pacer() -> GeminiApiRateLimiter:
    """Return the global Gemini API rate limiter singleton."""
    global _GLOBAL_GEMINI_API_PACER
    if _GLOBAL_GEMINI_API_PACER is None:
        _GLOBAL_GEMINI_API_PACER = GeminiApiRateLimiter(
            min_interval_seconds=GEMINI_API_MIN_REQUEST_INTERVAL_SECONDS
        )
    return _GLOBAL_GEMINI_API_PACER


# ==============================================================================
# GLOBAL GROQ API RATE LIMITER (Thread-Safe Centralized Pacer)
# ==============================================================================

class GroqApiRateLimiter:
    """
    Centralized, thread-safe, sliding-window token-aware and request-aware rate limiter for Groq API.
    Enforces the documented 8,000 TPM (Tokens Per Minute) and 30 RPM limits on Groq free tier.
    Tracks rolling token usage over a 60-second sliding window, accounts for estimated request tokens
    before admission, and records actual response token counts after completion.
    """

    def __init__(
        self,
        tpm_limit: int = GROQ_TPM_LIMIT,
        rpm_limit: int = GROQ_RPM_LIMIT,
        min_interval_seconds: float = GROQ_MIN_REQUEST_INTERVAL_SECONDS,
        window_seconds: float = 60.0,
        default_estimated_tokens: int = 2600,
        time_fn: Optional[Callable[[], float]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ):
        self.tpm_limit = max(100, tpm_limit)
        self.rpm_limit = max(1, rpm_limit)
        self.min_interval_seconds = max(0.0, min_interval_seconds)
        self.window_seconds = max(1.0, window_seconds)
        self.default_estimated_tokens = default_estimated_tokens
        self._lock = threading.Lock()
        self._history: list[tuple[float, int, str]] = []  # [(timestamp, token_count, req_id)]
        self._last_request_time: float = 0.0
        self._last_request_id: str = ""
        self._total_requests_admitted: int = 0
        self._total_wait_seconds: float = 0.0
        self._time_fn = time_fn or time.time
        self._sleep_fn = sleep_fn or time.sleep

    def _prune_history(self, now: float) -> None:
        """Remove entries outside the active sliding window."""
        cutoff = now - self.window_seconds
        self._history = [entry for entry in self._history if entry[0] > cutoff]

    def _get_rolling_tokens(self) -> int:
        """Calculate total tokens consumed within the current active sliding window."""
        return sum(entry[1] for entry in self._history)

    def acquire(
        self,
        caller_id: str = "unknown",
        video_id: Optional[str] = None,
        attempt: int = 1,
        estimated_tokens: Optional[int] = None,
    ) -> float:
        """
        Admit a request through the token-aware rate limiter.
        If admitting estimated_tokens would exceed tpm_limit or rpm_limit, waits until sufficient tokens expire.
        Returns the duration (seconds) waited before admission.
        """
        est_tokens = estimated_tokens if estimated_tokens is not None else self.default_estimated_tokens
        req_id = f"groq_{video_id or 'anon'}_{attempt}_{self._total_requests_admitted + 1}"

        with self._lock:
            total_waited = 0.0

            while True:
                now = self._time_fn()
                self._prune_history(now)
                rolling_tokens = self._get_rolling_tokens()
                req_count = len(self._history)
                elapsed_since_last = now - self._last_request_time if self._last_request_time > 0 else 999.0

                wait_time = 0.0

                # 1. Check TPM budget
                if rolling_tokens + est_tokens > self.tpm_limit and self._history:
                    tokens_to_free = (rolling_tokens + est_tokens) - self.tpm_limit
                    freed = 0
                    expire_time = now
                    for ts, tokens, _ in self._history:
                        freed += tokens
                        expire_time = ts + self.window_seconds + 0.1
                        if freed >= tokens_to_free:
                            break
                    tpm_wait = max(0.0, expire_time - now)
                    if tpm_wait > wait_time:
                        wait_time = tpm_wait

                # 2. Check RPM limit
                if req_count >= self.rpm_limit and self._history:
                    oldest_ts = self._history[0][0]
                    rpm_wait = max(0.0, oldest_ts + self.window_seconds + 0.1 - now)
                    if rpm_wait > wait_time:
                        wait_time = rpm_wait

                # 3. Check min interval gap
                if self._last_request_time > 0 and elapsed_since_last < self.min_interval_seconds:
                    gap_wait = self.min_interval_seconds - elapsed_since_last
                    if gap_wait > wait_time:
                        wait_time = gap_wait

                if wait_time > 0.01:
                    total_waited += wait_time
                    self._sleep_fn(wait_time)
                    # Loop back around to prune and re-check after sleep
                    continue
                else:
                    break

            admit_time = self._time_fn()
            self._history.append((admit_time, est_tokens, req_id))
            self._last_request_time = admit_time
            self._last_request_id = req_id
            self._total_requests_admitted += 1
            self._total_wait_seconds += total_waited

            logger.info(
                f"[TAI][GROQ_API][PACER] request_admitted caller={caller_id} video_id={video_id or 'none'} "
                f"attempt={attempt} estimated_tokens={est_tokens} rolling_tokens={rolling_tokens} "
                f"token_limit={self.tpm_limit} wait_time={total_waited:.3f}s total_admitted={self._total_requests_admitted}"
            )
            return total_waited

    def record_usage(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        request_id: Optional[str] = None,
        caller_id: str = "unknown",
        video_id: Optional[str] = None,
        headers: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Record actual token usage from a completed API response, updating the estimated token count.
        """
        actual_tokens = total_tokens if total_tokens > 0 else (prompt_tokens + completion_tokens)
        target_id = request_id or self._last_request_id

        with self._lock:
            if target_id and self._history:
                for i, (ts, est, r_id) in enumerate(self._history):
                    if r_id == target_id:
                        self._history[i] = (ts, actual_tokens, r_id)
                        break
            elif self._history:
                ts, est, r_id = self._history[-1]
                self._history[-1] = (ts, actual_tokens, r_id)

            logger.info(
                f"[TAI][GROQ_API][USAGE] caller={caller_id} video_id={video_id or 'none'} "
                f"prompt_tokens={prompt_tokens} completion_tokens={completion_tokens} total_tokens={actual_tokens}"
            )
            if headers:
                rem_tok = headers.get("x-ratelimit-remaining-tokens")
                rst_tok = headers.get("x-ratelimit-reset-tokens")
                rem_req = headers.get("x-ratelimit-remaining-requests")
                if rem_tok or rst_tok or rem_req:
                    logger.debug(
                        f"[TAI][GROQ_API][RATE_LIMIT_HEADERS] remaining_tokens={rem_tok} reset_tokens={rst_tok} remaining_requests={rem_req}"
                    )

    def get_stats(self) -> Dict[str, Any]:
        with self._lock:
            now = self._time_fn()
            self._prune_history(now)
            return {
                "tpm_limit": self.tpm_limit,
                "rpm_limit": self.rpm_limit,
                "min_interval_seconds": self.min_interval_seconds,
                "rolling_tokens": self._get_rolling_tokens(),
                "active_requests_in_window": len(self._history),
                "total_requests_admitted": self._total_requests_admitted,
                "total_wait_seconds": round(self._total_wait_seconds, 4),
                "last_request_time": self._last_request_time,
                "last_request_id": self._last_request_id,
            }

    def reset(self) -> None:
        with self._lock:
            self._history.clear()
            self._last_request_time = 0.0
            self._last_request_id = ""
            self._total_requests_admitted = 0
            self._total_wait_seconds = 0.0


_GLOBAL_GROQ_API_PACER: Optional[GroqApiRateLimiter] = None


def get_global_groq_api_pacer() -> GroqApiRateLimiter:
    """Return the global Groq API rate limiter singleton."""
    global _GLOBAL_GROQ_API_PACER
    if _GLOBAL_GROQ_API_PACER is None:
        _GLOBAL_GROQ_API_PACER = GroqApiRateLimiter(
            tpm_limit=GROQ_TPM_LIMIT,
            rpm_limit=GROQ_RPM_LIMIT,
            min_interval_seconds=GROQ_MIN_REQUEST_INTERVAL_SECONDS,
        )
    return _GLOBAL_GROQ_API_PACER




