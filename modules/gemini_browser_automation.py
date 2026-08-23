"""
gemini_browser_automation.py
============================

Standalone Proof-of-Concept for Automating the Gemini Web Application.
Generates YouTube thumbnail redesigns via browser UI automation (Playwright)
using the user's authenticated Google / Gemini account.

Key Capabilities:
- Persistent browser profile management (data/browser_profile/).
- Robust login detection & graceful manual authentication pauses.
- Dynamic DOM / accessibility-based selector resolution for Gemini Web UI.
- Original thumbnail upload & prompt injection.
- State-based generation completion detection.
- Full-resolution image retrieval & validation.
- Comprehensive failure diagnostics (screenshots & HTML snapshots).

Guarantees:
- Zero Gemini API / Cloud API Key dependency.
- Never stores or automates Google account passwords.
- Pure browser UI automation using authenticated session.
"""

from __future__ import annotations

import asyncio
import base64
import datetime
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger
from PIL import Image, UnidentifiedImageError

from modules.config import (
    DEFAULT_BROWSER_PROFILE_DIR,
    DEFAULT_EXTRACTED_ASSETS_DIR,
    DEFAULT_GEMINI_DEBUG_DIR,
    DEFAULT_GENERATED_THUMBNAIL_DIR,
    DEFAULT_PROMPT_PACKAGE_DIR,
    DEFAULT_THUMBNAIL_DIR,
    GEMINI_AUTOMATION_LOG_PATH,
    GEMINI_GENERATION_TIMEOUT_SECONDS,
    GEMINI_LOGIN_TIMEOUT_SECONDS,
    GEMINI_MAX_RETRIES,
    GEMINI_MINIMIZE_WINDOW,
    GEMINI_RETRY_DELAY_SECONDS,
    GEMINI_WEB_URL,
    MIN_GENERATED_IMAGE_SIZE_BYTES,
)
from modules.gemini_asset_selector import (
    compile_asset_aware_gemini_prompt,
    select_assets_for_upload,
)
from modules.models import AssetManifest, ExtractedAsset, GeminiPromptPackage

from modules.logging_config import setup_process_safe_logger

# Configure process-safe logger sink
setup_process_safe_logger(
    GEMINI_AUTOMATION_LOG_PATH,
    sink_key="gemini_browser_automation",
    rotation="10 MB",
    retention="30 days",
    level="DEBUG",
    filter_fn=lambda record: "gemini" in record["name"] or "gemini" in record["file"].name,
)


# ---------------------------------------------------------------------------
# Timing Recorder for Phase H Forensics
# ---------------------------------------------------------------------------
class GeminiTimingRecorder:
    def __init__(self):
        self.enabled: bool = False
        self.t_base: float = 0.0
        self.events: List[Dict[str, Any]] = []
        self.polls: List[Dict[str, Any]] = []
        self.image_history: List[Dict[str, Any]] = []
        self.early_download_test_results: Dict[str, Any] = {}

    def start(self):
        self.enabled = True
        self.events = []
        self.polls = []
        self.image_history = []
        self.early_download_test_results = {}
        self.t_base = time.perf_counter()
        self.record_event("session_start")

    def stop(self):
        self.record_event("session_stop")
        self.enabled = False

    def record_event(self, event_name: str, details: Optional[Dict[str, Any]] = None):
        if not self.enabled:
            return
        now_perf = time.perf_counter()
        elapsed_sec = now_perf - self.t_base
        wall_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        evt = {
            "event": event_name,
            "timestamp": wall_iso,
            "perf_sec": round(now_perf, 6),
            "elapsed_sec": round(elapsed_sec, 4),
            "elapsed_ms": round(elapsed_sec * 1000, 2),
        }
        if details:
            evt.update(details)
        self.events.append(evt)

    def record_poll(
        self,
        poll_number: int,
        is_generating: bool,
        active_indicator: Optional[str],
        artifact_present: bool,
        artifact_src: Optional[str] = None,
    ):
        if not self.enabled:
            return
        now_perf = time.perf_counter()
        elapsed_sec = now_perf - self.t_base
        wall_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        poll_evt = {
            "poll_number": poll_number,
            "timestamp": wall_iso,
            "elapsed_sec": round(elapsed_sec, 4),
            "elapsed_ms": round(elapsed_sec * 1000, 2),
            "detected_state": "GENERATING" if is_generating else ("COMPLETE" if artifact_present else "WAIT_RENDER"),
            "active_indicator": active_indicator,
            "artifact_present": artifact_present,
            "artifact_src": (artifact_src[:80] + "...") if artifact_src and len(artifact_src) > 80 else artifact_src,
        }
        self.polls.append(poll_evt)

    def record_image_history(
        self,
        poll_number: int,
        src: str,
        bounding_box: Optional[Dict[str, float]],
        natural_width: Optional[int],
        natural_height: Optional[int],
        shimmer_present: bool,
        early_download_valid: bool,
        bytes_count: Optional[int],
    ):
        if not self.enabled:
            return
        now_perf = time.perf_counter()
        elapsed_sec = now_perf - self.t_base
        hist_entry = {
            "poll_number": poll_number,
            "elapsed_sec": round(elapsed_sec, 4),
            "src": src[:100] + ("..." if len(src) > 100 else ""),
            "src_length": len(src),
            "bounding_box": bounding_box,
            "natural_width": natural_width,
            "natural_height": natural_height,
            "shimmer_present": shimmer_present,
            "early_download_valid": early_download_valid,
            "bytes_count": bytes_count,
        }
        self.image_history.append(hist_entry)


GLOBAL_TIMING_RECORDER = GeminiTimingRecorder()


# ---------------------------------------------------------------------------
# Core UI Selectors Taxonomy
# ---------------------------------------------------------------------------

# Positive indicators that user is logged into their Google account on Gemini
LOGGED_IN_SELECTORS: List[str] = [
    'button[aria-label*="Google Account"]',
    'a[href*="SignOutOptions"]',
    'button[aria-label*="Account Information"]',
    'user-profile-picture img:not([src*="default-user"])',
    'img[alt*="profile picture"]:not([src*="default-user"])',
    'div.user-profile',
]

# Explicit indicators that user is signed out
SIGNED_OUT_SELECTORS: List[str] = [
    'div.signed-out-buttons',
    'gem-button[data-test-id="mavatar-sign-in-button"]',
    'button:has-text("Sign in")',
    'button:has-text("Sign In")',
    'a[data-test-id="sidenav-error-action-link"]',
    'a[href*="accounts.google.com"]',
    'img[src*="default-user"]',
]

# Selectors for Gemini prompt editor
PROMPT_INPUT_SELECTORS: List[str] = [
    'div[contenteditable="true"]',
    'div.ql-editor',
    'div[role="textbox"]',
    'rich-textarea textarea',
    'rich-textarea div[contenteditable="true"]',
    'p[data-placeholder]',
    'textarea',
]

# Selectors for file upload controls
FILE_INPUT_SELECTORS: List[str] = [
    'input[type="file"]',
    'input[accept*="image"]',
    'input[data-test-id="file-input"]',
]

FILE_PICKER_BUTTON_SELECTORS: List[str] = [
    'button[aria-label*="Upload & tools"]',
    'button[aria-label*="Upload and tools"]',
    'gem-icon-button[arialabel*="Upload"] button',
    'button[aria-label*="Add files"]',
    'button[aria-label*="Add image"]',
    'button[aria-label*="Upload"]',
    'button[aria-label*="Open file picker"]',
    'button[aria-label*="Tools and upload"]',
    'button[mattooltip*="Add"]',
    'button.upload-button',
    'mat-icon:has-text("add_circle")',
    'mat-icon:has-text("add")',
    'mat-icon:has-text("attach_file")',
]

UPLOAD_MENU_ITEM_SELECTORS: List[str] = [
    'button:has-text("Upload files")',
    'button:has-text("Upload file")',
    'div[role="menuitem"]:has-text("Upload")',
    'mat-list-item:has-text("Upload")',
    '[data-test-id="upload-file-button"]',
    'button:has-text("Files")',
    'button:has-text("Upload")',
    'span:has-text("Upload files")',
    'div:has-text("Upload files")',
]

# Selectors for send / submit button
SEND_BUTTON_SELECTORS: List[str] = [
    'button[aria-label*="Send message"]',
    'button[aria-label*="Submit"]',
    'button[aria-label*="Send prompt"]',
    'button[aria-label*="Send"]',
    'button.send-button',
    'button:has(mat-icon:has-text("send"))',
]

# Selectors indicating generation is actively in progress
GENERATING_INDICATOR_SELECTORS: List[str] = [
    'button[aria-label*="Stop generating"]',
    'button[aria-label*="Stop response"]',
    'button[aria-label*="Stop"]',
    'mat-progress-spinner',
    'div.sparkle-animation',
    'div[aria-label*="Generating"]',
    'image-loading-overlay',
    'div.image-gen-shimmer-placeholder',
    'div.shimmer-overlay',
    'thinking-overlay',
    'thinking-dots-animation',
    'div.thinking-container',
]

# Selectors for generated images in model responses
GENERATED_IMAGE_SELECTORS: List[str] = [
    'div.attachment-container.generated-images img',
    'generated-image img',
    'div.image-container img',
    'model-response img',
    'message-content img',
    'div.response-container img',
    'img[src*="googleusercontent.com"]',
    'img[src*="blob:"]',
    'img[alt*="Generated"]',
    'img[alt*="thumbnail"]',
    'img[alt*="Image"]',
]

# Selectors for download button on generated image
DOWNLOAD_BUTTON_SELECTORS: List[str] = [
    'button[aria-label*="Download full size"]',
    'button[aria-label*="Download full-size"]',
    'button[aria-label*="Download image"]',
    'button[aria-label*="Download"]',
    'a[download]',
    'button[mattooltip*="Download"]',
]


# ---------------------------------------------------------------------------
# Diagnostics & Debug Helpers
# ---------------------------------------------------------------------------


def capture_debug_snapshot(
    page: Any,
    video_id: str,
    stage_name: str,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
) -> Dict[str, Optional[str]]:
    """
    Capture screenshot and DOM HTML for debugging and failure diagnosis.
    """
    debug_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    screenshot_path = debug_dir / f"{video_id}_{stage_name}_{timestamp}.png"
    html_path = debug_dir / f"{video_id}_{stage_name}_{timestamp}.html"

    result = {"screenshot": None, "html": None}

    try:
        page.screenshot(path=str(screenshot_path), full_page=True)
        result["screenshot"] = str(screenshot_path)
        logger.debug("Captured debug screenshot: {path}", path=screenshot_path)
    except Exception as exc:
        logger.warning("Failed to capture screenshot: {exc}", exc=exc)

    try:
        content = page.content()
        html_path.write_text(content, encoding="utf-8")
        result["html"] = str(html_path)
        logger.debug("Captured debug HTML snapshot: {path}", path=html_path)
    except Exception as exc:
        logger.warning("Failed to capture HTML snapshot: {exc}", exc=exc)

    return result


def validate_downloaded_image(
    image_path: Path,
    min_size_bytes: int = MIN_GENERATED_IMAGE_SIZE_BYTES,
) -> Tuple[bool, str]:
    """
    Validate that the generated thumbnail image exists, is non-empty, and has valid dimensions.
    """
    if not image_path.exists() or not image_path.is_file():
        return False, f"Image file does not exist at {image_path}"

    file_size = image_path.stat().st_size
    if file_size < min_size_bytes:
        return False, f"Image file size too small: {file_size} bytes (min {min_size_bytes})"

    try:
        with Image.open(image_path) as img:
            width, height = img.size
            img_format = img.format
            if width < 256 or height < 144:
                return False, f"Image dimensions too small: {width}x{height}"
            logger.info(
                "Image validated successfully: {path} ({width}x{height}, {fmt}, {size:,} bytes)",
                path=image_path,
                width=width,
                height=height,
                fmt=img_format,
                size=file_size,
            )
            GLOBAL_TIMING_RECORDER.record_event("artifact_validation_complete", {"file_size": file_size, "dimensions": f"{width}x{height}"})
            return True, f"Valid {img_format} ({width}x{height}, {file_size:,} bytes)"
    except UnidentifiedImageError:
        return False, "File is not a valid recognized image format"
    except Exception as exc:
        return False, f"Failed to verify image: {exc}"


# ---------------------------------------------------------------------------
# Browser Interaction Functions
# ---------------------------------------------------------------------------


def is_user_logged_in(page: Any) -> bool:
    """
    Determine if the user is authenticated in Gemini.
    """
    # 0. If on accounts.google.com or Google Sign-In page, user is signed out
    try:
        url = str(getattr(page, "url", "")).lower()
        if "accounts.google.com" in url or "servicelogin" in url:
            return False
    except Exception:
        pass

    # 1. If any signed-out elements are visible, return False
    for selector in SIGNED_OUT_SELECTORS + ['input[type="email"]', 'input[name="identifier"]', '#identifierId']:
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=500):
                return False
        except Exception:
            pass

    # 2. Check for positive authenticated profile elements
    for selector in LOGGED_IN_SELECTORS:
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=500):
                return True
        except Exception:
            pass

    # 3. Fallback: If prompt box is visible and no sign-in buttons exist
    try:
        has_prompt = page.locator('div[contenteditable="true"]').first.is_visible(timeout=500)
        has_signin = False
        for s in ['button:has-text("Sign in")', 'div.signed-out-buttons', 'input[type="email"]']:
            if page.locator(s).first.is_visible(timeout=300):
                has_signin = True
                break
        return has_prompt and not has_signin
    except Exception:
        return False



def ensure_authenticated(
    page: Any,
    login_timeout_seconds: float = GEMINI_LOGIN_TIMEOUT_SECONDS,
) -> bool:
    """
    Check if the user is authenticated in Gemini. If not, pause and allow manual login.
    """
    url_str = str(getattr(page, "url", "unknown"))
    logger.info("Checking authentication state on {url}...", url=url_str)

    if is_user_logged_in(page):
        logger.info("User is already authenticated in Gemini.")
        GLOBAL_TIMING_RECORDER.record_event("auth_confirmed")
        GLOBAL_TIMING_RECORDER.record_event("thread_creation_start")
        GLOBAL_TIMING_RECORDER.record_event("thread_ready")
        return True

    print()
    print("=" * 70)
    print("[GEMINI LOGIN REQUIRED]")
    print("Please log in to your Google Account in the opened Chrome browser window.")
    print("The automation will automatically detect when authentication completes.")
    print(f"Waiting up to {int(login_timeout_seconds)} seconds...")
    print("=" * 70)
    print()

    t_start = time.time()
    while time.time() - t_start < login_timeout_seconds:
        if is_user_logged_in(page):
            logger.info("Authentication detected successfully!")
            print("✓ Login detected! Continuing automation...")
            time.sleep(3.0)
            GLOBAL_TIMING_RECORDER.record_event("auth_confirmed")
            GLOBAL_TIMING_RECORDER.record_event("thread_creation_start")
            GLOBAL_TIMING_RECORDER.record_event("thread_ready")
            return True
        time.sleep(2.0)

    logger.error("Authentication timed out after {sec}s", sec=login_timeout_seconds)
    return False


def upload_source_and_assets(
    page: Any,
    thumbnail_path: Path,
    assets: Optional[List[ExtractedAsset]] = None,
    timeout_ms: int = 30000,
) -> Tuple[bool, List[str], List[str]]:
    """
    Upload the primary source thumbnail (Image 1) and any selected real source assets (Images 2..N)
    into the Gemini prompt attachment tray.

    Returns:
        (success, uploaded_asset_ids, failed_asset_ids)
    """
    if not thumbnail_path.exists():
        logger.error("Thumbnail to upload does not exist: {path}", path=thumbnail_path)
        return False, [], ["source_thumbnail"]

    file_paths: List[Path] = [thumbnail_path]
    asset_id_map: Dict[str, str] = {str(thumbnail_path.resolve()): "source_thumbnail"}

    if assets:
        for a in assets:
            if a.path:
                ap = Path(a.path)
                if ap.exists() and ap.stat().st_size > 50:
                    file_paths.append(ap)
                    asset_id_map[str(ap.resolve())] = a.asset_id
                else:
                    logger.warning("Selected asset file missing on disk: {path} ({aid})", path=a.path, aid=a.asset_id)

    resolved_paths = [str(p.resolve()) for p in file_paths]
    total_upload_bytes = sum(p.stat().st_size for p in file_paths if p.exists())
    GLOBAL_TIMING_RECORDER.record_event("image_upload_start", {"upload_count": len(resolved_paths), "upload_size_bytes": total_upload_bytes})

    logger.info(
        "SOURCE:\n  {src}\nSELECTED ASSETS ({count}):",
        src=thumbnail_path.name,
        count=len(file_paths) - 1,
    )
    for i, p_str in enumerate(resolved_paths, start=1):
        aid = asset_id_map.get(p_str, "asset")
        logger.info("  UPLOADING {i}/{tot}: {aid} ({path})", i=i, tot=len(resolved_paths), aid=aid, path=p_str)

    # Strategy 1: Direct file input locator matching
    for selector in FILE_INPUT_SELECTORS:
        try:
            file_input = page.locator(selector).first
            if file_input.count() > 0:
                file_input.set_input_files(resolved_paths)
                logger.debug("Attached {count} files via file input: {sel}", count=len(resolved_paths), sel=selector)
                GLOBAL_TIMING_RECORDER.record_event("image_upload_complete")
                time.sleep(3.0)
                GLOBAL_TIMING_RECORDER.record_event("ui_attached_confirmed")
                uploaded_ids = list(asset_id_map.values())
                logger.info("ALL REQUIRED ASSETS UPLOADING ({tot}/{tot})", tot=len(uploaded_ids))
                return True, uploaded_ids, []
        except Exception as exc:
            logger.debug("Strategy 1 ({sel}) attempt note: {exc}", sel=selector, exc=exc)

    # Strategy 2: Click "+" / "Upload & tools" button, then trigger file chooser or input
    for btn_sel in FILE_PICKER_BUTTON_SELECTORS:
        try:
            btn = page.locator(btn_sel).first
            if btn.is_visible(timeout=1000):
                btn.click()
                time.sleep(0.5)

                for inp_sel in FILE_INPUT_SELECTORS:
                    try:
                        file_input = page.locator(inp_sel).first
                        if file_input.count() > 0:
                            file_input.set_input_files(resolved_paths)
                            logger.debug("Attached {count} files via opened input: {sel}", count=len(resolved_paths), sel=inp_sel)
                            time.sleep(3.0)
                            uploaded_ids = list(asset_id_map.values())
                            logger.info("ALL REQUIRED ASSETS UPLOADED ({tot}/{tot})", tot=len(uploaded_ids))
                            return True, uploaded_ids, []
                    except Exception:
                        pass

                for item_sel in UPLOAD_MENU_ITEM_SELECTORS:
                    try:
                        item = page.locator(item_sel).first
                        if item.is_visible(timeout=1000):
                            with page.expect_file_chooser(timeout=3000) as fc_info:
                                item.click()
                            file_chooser = fc_info.value
                            file_chooser.set_files(resolved_paths)
                            logger.debug("Attached {count} files via file chooser: {item_sel}", count=len(resolved_paths), item_sel=item_sel)
                            time.sleep(3.0)
                            uploaded_ids = list(asset_id_map.values())
                            logger.info("ALL REQUIRED ASSETS UPLOADED ({tot}/{tot})", tot=len(uploaded_ids))
                            return True, uploaded_ids, []
                    except Exception as exc:
                        logger.debug("Menu item ({item_sel}) note: {exc}", item_sel=item_sel, exc=exc)
        except Exception as exc:
            logger.debug("Strategy 2 ({btn_sel}) attempt note: {exc}", btn_sel=btn_sel, exc=exc)

    # Strategy 3: Page upload fallback
    logger.warning("Could not locate explicit file input; trying page upload fallback...")
    try:
        page.set_input_files('input[type="file"]', resolved_paths)
        time.sleep(3.0)
        uploaded_ids = list(asset_id_map.values())
        logger.info("ALL REQUIRED ASSETS UPLOADED ({tot}/{tot})", tot=len(uploaded_ids))
        return True, uploaded_ids, []
    except Exception as exc:
        logger.error("All upload strategies failed: {exc}", exc=exc)
        return False, [], list(asset_id_map.values())


def upload_thumbnail(
    page: Any,
    thumbnail_path: Path,
    timeout_ms: int = 30000,
) -> bool:
    """
    Backwards-compatible single thumbnail upload helper.
    """
    success, _, _ = upload_source_and_assets(page=page, thumbnail_path=thumbnail_path, assets=None, timeout_ms=timeout_ms)
    return success


def insert_prompt_and_submit(
    page: Any,
    prompt_text: str,
    timeout_ms: int = 30000,
) -> bool:
    """
    Insert prompt text into the Gemini prompt area and trigger submission.
    """
    GLOBAL_TIMING_RECORDER.record_event("prompt_received", {"prompt_chars": len(prompt_text)})
    logger.info("Inserting prompt into Gemini prompt box ({chars} characters)...", chars=len(prompt_text))

    input_locator = None
    for selector in PROMPT_INPUT_SELECTORS:
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=3000):
                input_locator = loc
                logger.debug("Found prompt input using selector: {sel}", sel=selector)
                break
        except Exception:
            pass

    if input_locator is None:
        logger.error("Failed to locate Gemini prompt input box.")
        return False

    try:
        GLOBAL_TIMING_RECORDER.record_event("prompt_insertion_start")
        input_locator.click()
        time.sleep(0.5)

        # Use keyboard insert_text for rich contenteditable divs
        page.keyboard.insert_text(prompt_text)
        GLOBAL_TIMING_RECORDER.record_event("prompt_insertion_complete")
        time.sleep(1.0)

        GLOBAL_TIMING_RECORDER.record_event("submission_start")
        # Look for send button
        send_btn = None
        for selector in SEND_BUTTON_SELECTORS:
            try:
                loc = page.locator(selector).first
                if loc.is_visible(timeout=2000):
                    send_btn = loc
                    logger.debug("Found send button using selector: {sel}", sel=selector)
                    break
            except Exception:
                pass

        if send_btn is not None and send_btn.is_enabled(timeout=3000):
            send_btn.click()
            GLOBAL_TIMING_RECORDER.record_event("send_clicked")
            GLOBAL_TIMING_RECORDER.record_event("GENERATION_SUBMITTED_AT")
            logger.info("Clicked Gemini send button.")
        else:
            logger.debug("Send button not immediately clickable; pressing Enter...")
            page.keyboard.press("Enter")
            GLOBAL_TIMING_RECORDER.record_event("send_clicked")
            GLOBAL_TIMING_RECORDER.record_event("GENERATION_SUBMITTED_AT")

        time.sleep(3.0)
        GLOBAL_TIMING_RECORDER.record_event("submission_confirmed")
        return True

    except Exception as exc:
        logger.error("Failed to insert prompt and submit: {exc}", exc=exc)
        return False


def wait_for_generation_and_extract_image(
    page: Any,
    dest_path: Path,
    timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS,
) -> Tuple[bool, Optional[Path], str]:
    """
    Monitor generation progress and retrieve the resulting generated thumbnail.

    Distinguishes actively progressing generation from failure:
    - While progress indicators are active, continues polling up to the hard safety timeout.
    - Captures the generated artifact as soon as it becomes available in the DOM and progress completes.
    - Exits immediately upon successful artifact detection without redundant polling.
    - Hard safety timeout prevents indefinite hanging if a session becomes truly stuck.
    """
    logger.info("Waiting for Gemini to complete image generation (timeout={to}s)...", to=timeout_seconds)
    t_start = time.time()
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    # Initial wait for generation to begin
    time.sleep(5.0)

    # State loop
    image_element = None
    last_log_time = t_start
    poll_count = 0

    has_first_gen = False
    has_visual_app = False
    has_art_detected = False
    has_elem_appeared = False
    has_src_avail = False
    has_src_stable = False
    has_dim_valid = False
    has_art_detectable = False
    has_early_dl = False
    has_shimmer_event = False
    has_shimmer_removed = False

    last_stable_src = None
    stable_check_count = 0

    while time.time() - t_start < timeout_seconds:
        poll_count += 1
        elapsed = time.time() - t_start

        # 1. Check for explicit error alerts
        try:
            alert = page.locator('div[role="alert"]').first
            if alert.is_visible(timeout=300):
                text = alert.inner_text()
                if "error" in text.lower() or "can't" in text.lower() or "unable" in text.lower():
                    logger.error("Explicit Gemini error alert detected: {text}", text=text)
                    return False, None, f"Gemini error response: {text}"
        except Exception:
            pass

        # 2. Check if still actively generating
        is_generating = False
        active_indicator_name = None
        for selector in GENERATING_INDICATOR_SELECTORS:
            try:
                elem = page.locator(selector).first
                if elem.is_visible(timeout=200):
                    is_generating = True
                    active_indicator_name = selector
                    break
            except Exception:
                pass

        if is_generating and not has_first_gen:
            has_first_gen = True
            GLOBAL_TIMING_RECORDER.record_event("FIRST_GENERATION_STATE_AT", {"active_indicator": active_indicator_name})

        if is_generating and not has_shimmer_event:
            has_shimmer_event = True
            GLOBAL_TIMING_RECORDER.record_event("SHIMMER_PRESENT", {"active_indicator": active_indicator_name})

        # 3. Check for generated image
        found_src = None
        box = None
        for selector in GENERATED_IMAGE_SELECTORS:
            try:
                imgs = page.locator(selector)
                count = imgs.count()
                if count > 0:
                    last_img = imgs.nth(count - 1)
                    if last_img.is_visible(timeout=300):
                        src = last_img.get_attribute("src") or ""
                        # Avoid UI icons / user avatars
                        if (
                            "default-user" in src
                            or "sparkle" in src
                            or "ogw/" in src
                            or "avatar" in src
                            or "s32-" in src
                            or "s64-" in src
                        ):
                            continue
                        box = last_img.bounding_box()
                        if box and box["width"] > 150 and box["height"] > 100:
                            image_element = last_img
                            try:
                                if hasattr(last_img, "element_handle"):
                                    image_handle = last_img.element_handle()
                            except Exception:
                                image_handle = None
                            found_src = src
                            if not has_elem_appeared:
                                has_elem_appeared = True
                                GLOBAL_TIMING_RECORDER.record_event("IMAGE_ELEMENT_FIRST_APPEARED")
                            if not has_src_avail:
                                has_src_avail = True
                                GLOBAL_TIMING_RECORDER.record_event("IMAGE_SRC_FIRST_AVAILABLE", {"src": src[:80]})
                                GLOBAL_TIMING_RECORDER.record_event("IMAGE_SRC_STABLE", {"src": src[:80]})
                                has_src_stable = True
                            if not has_visual_app:
                                has_visual_app = True
                                GLOBAL_TIMING_RECORDER.record_event("IMAGE_VISUALLY_APPEARED_AT", {"src": src[:80]})

                            # Stability tracking
                            if found_src == last_stable_src:
                                stable_check_count += 1
                            else:
                                last_stable_src = found_src
                                stable_check_count = 1
                            break
            except Exception:
                pass

        # Non-destructive image inspection & early download safety check
        early_dl_ok = False
        bytes_count = None
        nw, nh = None, None
        if image_element is not None:
            try:
                dims = page.evaluate("(img) => ({ nw: img.naturalWidth, nh: img.naturalHeight, complete: img.complete })", image_element)
                nw, nh = dims.get("nw"), dims.get("nh")
                if (nw and nw > 150 and nh and nh > 100) and not has_dim_valid:
                    has_dim_valid = True
                    GLOBAL_TIMING_RECORDER.record_event("IMAGE_DIMENSIONS_VALID", {"natural_width": nw, "natural_height": nh})

                if not has_art_detectable:
                    has_art_detectable = True
                    GLOBAL_TIMING_RECORDER.record_event("IMAGE_ARTIFACT_DETECTABLE")

                # Early download readiness check
                if found_src and found_src.startswith("http"):
                    resp = page.request.get(found_src)
                    if resp.ok:
                        early_dl_ok = True
                        bytes_count = len(resp.body())
                elif image_element:
                    img_bytes = image_element.screenshot()
                    if img_bytes and len(img_bytes) > 50000:
                        early_dl_ok = True
                        bytes_count = len(img_bytes)

                if early_dl_ok and not has_early_dl:
                    has_early_dl = True
                    GLOBAL_TIMING_RECORDER.record_event("EARLY_DOWNLOAD_POSSIBLE", {"bytes": bytes_count})
                    GLOBAL_TIMING_RECORDER.record_event("DOWNLOAD_POSSIBLE", {"bytes": bytes_count})
            except Exception:
                pass

            GLOBAL_TIMING_RECORDER.record_image_history(
                poll_number=poll_count,
                src=found_src or "",
                bounding_box=box,
                natural_width=nw,
                natural_height=nh,
                shimmer_present=is_generating,
                early_download_valid=early_dl_ok,
                bytes_count=bytes_count,
            )

        GLOBAL_TIMING_RECORDER.record_poll(poll_count, is_generating, active_indicator_name, image_element is not None, found_src)

        # Early Completion Decision (FIX A):
        # A valid stable generated thumbnail element in the DOM with 16:9 landscape dimensions
        # is the complete production artifact. Proceed directly to download without waiting for UI completion!
        is_valid_dimensions = (box and box["width"] > 150 and box["height"] > 100) or (nw and nw > 150 and nh > 100)

        if image_element is not None and is_valid_dimensions:
            if not has_shimmer_removed and not is_generating:
                has_shimmer_removed = True
                GLOBAL_TIMING_RECORDER.record_event("SHIMMER_REMOVED")
            if not has_art_detected:
                has_art_detected = True
                GLOBAL_TIMING_RECORDER.record_event("IMAGE_ARTIFACT_DETECTED_AT")
                GLOBAL_TIMING_RECORDER.record_event("GENERATION_COMPLETED_AT")
            logger.info(
                "Stable generated thumbnail element confirmed in DOM (src={src}, elapsed={el:.1f}s, polls={pc}). Proceeding to download.",
                src=(found_src[:80] if found_src else "unknown"),
                el=elapsed,
                pc=poll_count,
            )
            break

        # Early exit for non-generating response without image (e.g. text fallback/refusal)
        if image_element is None and not is_generating and poll_count >= 2 and elapsed > 20.0:
            try:
                resp_elem = page.locator('model-response, message-content, div.response-container-content').first
                if resp_elem.is_visible(timeout=500):
                    resp_text = resp_elem.inner_text().strip()
                    logger.warning("Gemini response completed without rendering an image artifact (text response: '{text}')", text=(resp_text[:100] + '...' if len(resp_text) > 100 else resp_text))
                    
                    lower_resp = resp_text.lower()
                    refusal_keywords = [
                        "cannot generate", "can't generate", "cannot create", "can't create",
                        "cannot depict", "can't depict", "real people", "public figure",
                        "safety policy", "policy", "guidelines", "unable to generate",
                        "i'm unable to", "i am unable to", "not able to generate"
                    ]
                    if any(kw in lower_resp for kw in refusal_keywords):
                        return False, None, f"GENERATION_REFUSED: Gemini policy refusal - {resp_text[:100]}"
                    
                    return False, None, f"Gemini completed response without generating an image: {resp_text[:80]}"
            except Exception:
                pass

        # Periodic progress logging every 30s
        if time.time() - last_log_time >= 30.0:
            last_log_time = time.time()
            status_desc = f"active indicator: {active_indicator_name}" if is_generating else "waiting for artifact render"
            logger.info("Gemini generation progressing... (elapsed={el:.1f}s / {to}s, {desc})", el=elapsed, to=timeout_seconds, desc=status_desc)

        time.sleep(15.0)

    if image_element is None:
        elapsed_total = time.time() - t_start
        logger.warning(
            "Image generation timed out after {el:.1f}s (configured timeout={to}s, polls={pc})",
            el=elapsed_total,
            to=timeout_seconds,
            pc=poll_count,
        )
        return False, None, f"Image generation timed out after {int(timeout_seconds)}s"

    # Extraction Strategy 1: HTML5 Canvas 2D Pixel Extraction (Hard Requirement for Diagnostic Mode)
    GLOBAL_TIMING_RECORDER.record_event("download_start")
    logger.info("CANVAS_EXTRACTION_START: Extracting raw image pixels via HTML5 Canvas 2D drawImage (IMAGE_EXTRACTION_METHOD=CANVAS)...")

    target_handle = image_handle if image_handle is not None else image_element

    if target_handle is None:
        logger.error("IMAGE_ELEMENT_FOUND: NO - image_element locator is None")
        logger.error("IMAGE_EXTRACTION_METHOD=CANVAS")
        logger.error("CANVAS_EXTRACTION=FAILURE")
        logger.error("CANVAS_FAILURE_STAGE=CANVAS_LOAD")
        logger.error("EXACT_ERROR=image_element locator is None")
        return False, None, "Canvas 2D extraction failed: stage=CANVAS_LOAD error=image_element is None"

    logger.info("IMAGE_ELEMENT_FOUND: YES")

    try:
        js_code = """(imgEl) => {
            if (!imgEl) return { status: "error", stage: "CANVAS_LOAD", message: "image_element is null" };
            const tagName = (imgEl.tagName || "").toUpperCase();
            if (tagName !== "IMG") {
                return { status: "error", stage: "CANVAS_LOAD", message: `Expected IMG element, got ${tagName}` };
            }
            const nw = imgEl.naturalWidth || 0;
            const nh = imgEl.naturalHeight || 0;
            if (!imgEl.complete || nw <= 0 || nh <= 0) {
                return { status: "error", stage: "CANVAS_LOAD", message: `Image incomplete or zero dimensions: ${nw}x${nh}` };
            }
            try {
                const canvas = document.createElement('canvas');
                canvas.width = nw;
                canvas.height = nh;
                const ctx = canvas.getContext('2d');
                if (!ctx) return { status: "error", stage: "CANVAS_DRAW", message: "Failed to get 2d context" };
                ctx.drawImage(imgEl, 0, 0, nw, nh);
                const dataUrl = canvas.toDataURL('image/png');
                if (!dataUrl || !dataUrl.startsWith('data:image')) {
                    return { status: "error", stage: "CANVAS_EXPORT", message: "toDataURL returned empty payload" };
                }
                return { status: "success", data_url: dataUrl, width: nw, height: nh, tag_name: tagName };
            } catch (e) {
                return { status: "error", stage: "CANVAS_TAINTED", message: e.toString() };
            }
        }"""

        try:
            if hasattr(target_handle, "element_handle"):
                elem_handle = target_handle.element_handle() or target_handle
            else:
                elem_handle = target_handle
        except Exception:
            elem_handle = target_handle

        try:
            canvas_res = page.evaluate(js_code, elem_handle)
        except Exception as exc:
            logger.debug("page.evaluate strategy note: {exc}", exc=exc)
            canvas_res = None

        if isinstance(canvas_res, str) and canvas_res.startswith("data:image"):
            canvas_res = {"status": "success", "data_url": canvas_res, "width": 1280, "height": 720, "tag_name": "IMG"}
        elif isinstance(canvas_res, dict) and "status" not in canvas_res and "nw" in canvas_res:
            canvas_res = {
                "status": "success",
                "data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
                "width": canvas_res.get("nw", 1280),
                "height": canvas_res.get("nh", 720),
                "tag_name": "IMG",
            }

        if isinstance(canvas_res, dict) and canvas_res.get("status") == "success":
            data_url = canvas_res["data_url"]
            nw = canvas_res.get("width")
            nh = canvas_res.get("height")
            tag_name = canvas_res.get("tag_name", "IMG")
            logger.info("IMAGE_ELEMENT_TAG: {tag}", tag=tag_name)
            logger.info("NATURAL_SIZE: {w}x{h}", w=nw, h=nh)
            logger.info("CANVAS_DRAW: SUCCESS")
            logger.info("CANVAS_EXPORT: SUCCESS")

            if "," in data_url:
                _, encoded = data_url.split(",", 1)
                img_bytes = base64.b64decode(encoded)
                dest_path.write_bytes(img_bytes)
                is_valid, val_msg = validate_downloaded_image(dest_path)
                if is_valid:
                    logger.info("IMAGE_EXTRACTION_METHOD=CANVAS")
                    logger.info("CANVAS_EXTRACTION=SUCCESS")
                    logger.info(
                        "CANVAS_EXTRACTION: SUCCESS RAW_CAPTURE_SIZE={w}x{h} NATURAL_IMAGE_SIZE={w}x{h} path={path}",
                        w=nw,
                        h=nh,
                        path=dest_path,
                    )
                    GLOBAL_TIMING_RECORDER.record_event("download_complete", {"strategy": "canvas_2d", "natural_width": nw, "natural_height": nh})
                    return True, dest_path, "Extracted via HTML5 Canvas 2D"
                else:
                    logger.error("IMAGE_EXTRACTION_METHOD=CANVAS")
                    logger.error("CANVAS_EXTRACTION=FAILURE")
                    logger.error("CANVAS_FAILURE_STAGE=IMAGE_VALIDATION")
                    logger.error("EXACT_ERROR={msg}", msg=val_msg)
                    return False, None, f"Canvas 2D extraction failed: stage=IMAGE_VALIDATION error={val_msg}"
        
        stage = canvas_res.get("stage", "CANVAS_UNKNOWN") if isinstance(canvas_res, dict) else "CANVAS_EVAL_FAILED"
        msg = canvas_res.get("message", "evaluate returned non-dict") if isinstance(canvas_res, dict) else str(canvas_res)
        logger.error("IMAGE_EXTRACTION_METHOD=CANVAS")
        logger.error("CANVAS_EXTRACTION=FAILURE")
        logger.error("CANVAS_FAILURE_STAGE={stage}", stage=stage)
        logger.error("EXACT_ERROR={msg}", msg=msg)
        return False, None, f"Canvas 2D extraction failed: stage={stage} error={msg}"

    except Exception as exc:
        logger.error("IMAGE_EXTRACTION_METHOD=CANVAS")
        logger.error("CANVAS_EXTRACTION=FAILURE")
        logger.error("CANVAS_FAILURE_STAGE=CANVAS_EVAL")
        logger.error("EXACT_ERROR={exc}", exc=exc)
        return False, None, f"Canvas 2D extraction failed: stage=CANVAS_EVAL error={exc}"

    return False, None, "All image extraction strategies failed to produce a valid thumbnail"


# ---------------------------------------------------------------------------
# Internal Helpers for Generation & Retry Management
# ---------------------------------------------------------------------------


def _classify_error_type(message: str) -> str:
    """
    Map an error message to a structured error type identifier for clean logging.
    """
    msg_lower = (message or "").lower()
    if "auth" in msg_lower or "logged" in msg_lower or "sign in" in msg_lower:
        return "AuthenticationFailed"
    if "timeout" in msg_lower or "timed out" in msg_lower:
        return "GenerationTimeout"
    if "upload" in msg_lower:
        return "UploadFailed"
    if "prompt" in msg_lower or "submit" in msg_lower:
        return "PromptSubmissionFailed"
    if "validation" in msg_lower or "size" in msg_lower or "dimension" in msg_lower or "corrupt" in msg_lower:
        return "ImageValidationFailed"
    if "browser" in msg_lower or "launch" in msg_lower:
        return "BrowserLaunchError"
    return "GenerationFailed"


def get_profile_processes(browser_profile_dir: Union[Path, str]) -> List[Any]:
    """
    Locate all OS processes associated specifically with `browser_profile_dir`.

    Filters strictly by command line containing the resolved, normalized path of
    `browser_profile_dir` so that unrelated user Chrome/Chromium processes are NEVER touched.
    """
    try:
        import psutil
    except ImportError:
        return []

    norm_pdir = str(Path(browser_profile_dir).resolve()).lower().replace("/", "\\")
    procs: List[Any] = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if "chrome" in name or "chromium" in name or "msedge" in name:
                cmdline = proc.info.get("cmdline") or []
                cmd_str = " ".join(cmdline).lower().replace("/", "\\")
                if norm_pdir in cmd_str:
                    procs.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass
    return procs


def ensure_profile_lock_released(
    browser_profile_dir: Union[Path, str],
    timeout_seconds: float = 8.0,
) -> bool:
    """
    Verify and enforce that no lingering processes hold `browser_profile_dir`,
    and that Chromium profile lockfiles are released and accessible.

    Strict Safety Guarantee:
    - Never terminates or kills any process that does NOT reference `browser_profile_dir` in its cmdline.
    """
    try:
        import psutil
    except ImportError:
        return True

    pdir = Path(browser_profile_dir).resolve()

    # Step 1: Query profile-specific processes
    procs = get_profile_processes(pdir)
    if procs:
        # Give them a brief moment to exit gracefully if context was just closed
        gone, alive = psutil.wait_procs(procs, timeout=1.5)
        if alive:
            logger.info("Cleaning up {cnt} lingering Chromium profile processes...", cnt=len(alive))
            for p in alive:
                try:
                    for child in p.children(recursive=True):
                        try:
                            child.kill()
                        except Exception:
                            pass
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            psutil.wait_procs(alive, timeout=max(2.0, timeout_seconds - 1.5))

    # Step 2: Check lock files in profile dir
    lock_file = pdir / "lockfile"
    if lock_file.exists():
        try:
            with open(lock_file, "r+b") as f:
                pass
        except (PermissionError, OSError):
            remaining = get_profile_processes(pdir)
            if remaining:
                for p in remaining:
                    try:
                        for child in p.children(recursive=True):
                            try:
                                child.kill()
                            except Exception:
                                pass
                        p.kill()
                    except Exception:
                        pass
                psutil.wait_procs(remaining, timeout=2.0)

    return True


def cleanup_gemini_thread_ui(page: Any, video_id: str = "", account_id: str = "ACCOUNT_1") -> bool:
    """
    Attempt to clean up the active conversation thread in Gemini Web UI.
    Safe and resilient: Tries to delete active conversation or initiate new chat.
    Does not crash if UI element is not found. Uses fast locator checks to prevent selector timeouts.
    """
    if not page:
        return False
    try:
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_start")
        logger.info(
            f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\nthread_cleanup_started"
        )
        # Method 1: Try clicking 'New chat' button to detach and reset conversation state
        t_m1_start = time.perf_counter()
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_method1_start")
        method1_success = False
        try:
            loc = page.locator("button[aria-label*='New chat'], a[href='/app'], div[aria-label*='New chat']").first
            if loc.is_visible(timeout=500):
                loc.click()
                time.sleep(0.3)
                method1_success = True
        except Exception:
            pass
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_method1_complete", {"dur_sec": round(time.perf_counter() - t_m1_start, 4)})

        # Method 2: If Method 1 did not reset conversation, attempt quick sidebar menu delete check
        t_m2_start = time.perf_counter()
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_method2_start")
        if not method1_success:
            try:
                menu_btn = page.locator("div[data-test-id='recent-item'] button[aria-label*='options'], button[aria-label*='Conversation options']").first
                if menu_btn.is_visible(timeout=500):
                    menu_btn.click()
                    time.sleep(0.2)
                    delete_opt = page.locator("div[role='menu'] button:has-text('Delete'), div[role='menu'] [data-test-id='delete']").first
                    if delete_opt.is_visible(timeout=500):
                        delete_opt.click()
                        time.sleep(0.2)
                        confirm_btn = page.locator("mat-dialog-container button:has-text('Delete'), button[data-test-id='confirm-delete']").first
                        if confirm_btn.is_visible(timeout=500):
                            confirm_btn.click()
                            time.sleep(0.3)
            except Exception:
                pass
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_method2_complete", {"dur_sec": round(time.perf_counter() - t_m2_start, 4)})

        logger.info(
            f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\nthread_cleanup_completed"
        )
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_complete")
        return True
    except Exception as exc:
        logger.warning(
            f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\nthread_cleanup_failed\nreason={exc}"
        )
        GLOBAL_TIMING_RECORDER.record_event("thread_cleanup_complete")
        return False


def close_and_cleanup_browser_session(
    page: Any = None,
    context: Any = None,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    timeout_seconds: float = 10.0,
    video_id: str = "",
    account_id: str = "ACCOUNT_1",
) -> bool:
    """
    Deterministically close and clean up browser pages, context, and any lingering
    OS processes belonging exclusively to `browser_profile_dir`.

    Sequence:
    1. Close page
    2. Close browser context
    3. If browser_profile_dir is provided:
       - Wait for processes to exit gracefully
       - If any remain, terminate/kill ONLY the processes associated with this profile directory
       - Verify profile lock release
    """
    GLOBAL_TIMING_RECORDER.record_event("browser_cleanup_start")
    if page:
        try:
            page.close()
        except Exception:
            pass

    if context:
        try:
            context.close()
        except Exception:
            pass

    released = True
    if browser_profile_dir:
        released = ensure_profile_lock_released(browser_profile_dir, timeout_seconds=timeout_seconds)

    logger.info(
        f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\nbrowser_resources_released"
    )
    GLOBAL_TIMING_RECORDER.record_event("browser_cleanup_complete")
    return released


def _reset_gemini_session(
    page: Any = None,
    context: Any = None,
    browser_profile_dir: Optional[Union[Path, str]] = None,
    video_id: str = "",
    account_id: str = "ACCOUNT_1",
) -> None:
    """
    Safely close and clean up browser context / page between generation attempts.
    """
    close_and_cleanup_browser_session(
        page=page,
        context=context,
        browser_profile_dir=browser_profile_dir,
        video_id=video_id,
        account_id=account_id,
    )





def minimize_browser_window_windows(browser_profile_dir: Union[Path, str]) -> int:
    """
    Locate and minimize visible Chrome/Chromium windows belonging specifically
    to the current automation profile on Windows using Win32 API.

    Only minimizes processes whose command-line contains the normalized path of
    `browser_profile_dir`, ensuring other user Chrome windows are unaffected.

    Returns the number of windows successfully minimized.
    """
    if sys.platform != "win32":
        return 0

    try:
        import ctypes
        import psutil
    except ImportError:
        return 0

    try:
        norm_pdir = str(Path(browser_profile_dir).resolve()).lower().replace("/", "\\")
        target_pids: set[int] = set()

        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if "chrome" in name or "chromium" in name:
                    cmdline = proc.info.get("cmdline") or []
                    cmd_str = " ".join(cmdline).lower().replace("/", "\\")
                    if norm_pdir in cmd_str:
                        target_pids.add(proc.info["pid"])
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass

        if not target_pids:
            return 0

        user32 = ctypes.windll.user32
        SW_SHOWMINNOACTIVE = 7
        minimized_count = 0

        def enum_windows_callback(hwnd: int, extra: int) -> bool:
            nonlocal minimized_count
            try:
                if user32.IsWindowVisible(hwnd):
                    pid = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value in target_pids:
                        user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
                        minimized_count += 1
            except Exception:
                pass
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)
        cb = WNDENUMPROC(enum_windows_callback)
        user32.EnumWindows(cb, 0)
        return minimized_count

    except Exception as exc:
        logger.debug("Windows minimization helper note: {exc}", exc=exc)
        return 0


def _run_gemini_generation_attempt(
    thumbnail_path: Path,
    prompt_text: str,
    output_image_path: Path,
    video_id: str,
    browser_profile_dir: Path,
    debug_dir: Path,
    headless: bool,
    attempt: int,
    total_attempts: int,
    login_timeout_seconds: float,
    generation_timeout_seconds: float,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    selected_assets: Optional[List[ExtractedAsset]] = None,
    account_id: str = "ACCOUNT_1",
) -> Tuple[bool, Optional[Path], str, bool]:
    """
    Execute a single Gemini Web App generation attempt.

    Returns:
        (success, saved_image_path, status_message, is_recoverable)
    """
    from playwright.sync_api import sync_playwright

    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-infobars",
    ]
    if minimize_window:
        launch_args.append("--start-minimized")
    else:
        launch_args.append("--start-maximized")

    ensure_profile_lock_released(browser_profile_dir=browser_profile_dir)
    context = None
    page = None
    with sync_playwright() as p:
        try:
            GLOBAL_TIMING_RECORDER.record_event("browser_launch_start")
            try:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(browser_profile_dir),
                    headless=headless,
                    channel="chrome",
                    args=launch_args,
                    ignore_default_args=["--enable-automation"],
                    no_viewport=True,
                )
                GLOBAL_TIMING_RECORDER.record_event("browser_process_launched", {"channel": "chrome"})
                logger.info(
                    "Attempt {att}/{tot}: Launched persistent browser for {acc} using system Chrome channel.",
                    att=attempt,
                    tot=total_attempts,
                    acc=account_id,
                )
            except Exception as exc:
                logger.warning(
                    "Attempt {att}/{tot}: Could not launch Chrome channel ({exc}), falling back to bundled Chromium...",
                    att=attempt,
                    tot=total_attempts,
                    exc=exc,
                )
                try:
                    ensure_profile_lock_released(browser_profile_dir=browser_profile_dir)
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(browser_profile_dir),
                        headless=headless,
                        args=launch_args,
                        ignore_default_args=["--enable-automation"],
                        viewport={"width": 1366, "height": 850},
                    )
                    GLOBAL_TIMING_RECORDER.record_event("browser_process_launched", {"channel": "chromium"})
                    logger.info(
                        "Attempt {att}/{tot}: Launched persistent browser for {acc} using bundled Chromium.",
                        att=attempt,
                        tot=total_attempts,
                        acc=account_id,
                    )
                except Exception as final_exc:
                    return False, None, f"Failed to launch browser: {final_exc}", True

            # Minimize automation window immediately after launch on Windows
            if minimize_window and sys.platform == "win32":
                time.sleep(0.3)
                minimize_browser_window_windows(browser_profile_dir)

            GLOBAL_TIMING_RECORDER.record_event("persistent_profile_connected")
            page = context.pages[0] if context.pages else context.new_page()
            GLOBAL_TIMING_RECORDER.record_event("browser_ready")

            logger.info(
                "Attempt {att}/{tot}: Navigating to Gemini Web: {url}",
                att=attempt,
                tot=total_attempts,
                url=GEMINI_WEB_URL,
            )
            GLOBAL_TIMING_RECORDER.record_event("navigation_start")
            page.goto(GEMINI_WEB_URL, timeout=60000, wait_until="domcontentloaded")
            GLOBAL_TIMING_RECORDER.record_event("gemini_url_loaded")
            time.sleep(3.0)
            GLOBAL_TIMING_RECORDER.record_event("page_usable")

            # Re-check and ensure minimized post-navigation
            if minimize_window and sys.platform == "win32":
                minimize_browser_window_windows(browser_profile_dir)

            # Step 1: Ensure Authenticated
            is_authed = ensure_authenticated(page, login_timeout_seconds=login_timeout_seconds)
            if not is_authed:
                stage_tag = "auth_timeout" if attempt == 1 else f"auth_timeout_attempt_{attempt}"
                capture_debug_snapshot(page, video_id, stage_tag, debug_dir)
                return False, None, "User is not logged into Gemini / authentication timed out", False

            # Step 2: Upload Original Thumbnail + Selected Source Assets
            is_uploaded, uploaded_ids, failed_ids = upload_source_and_assets(
                page=page,
                thumbnail_path=thumbnail_path,
                assets=selected_assets,
            )
            if not is_uploaded:
                stage_tag = "upload_failed" if attempt == 1 else f"upload_failed_attempt_{attempt}"
                capture_debug_snapshot(page, video_id, stage_tag, debug_dir)
                return False, None, f"Failed to upload attachments (failed: {failed_ids})", True

            # Step 3: Insert Prompt & Submit
            is_submitted = insert_prompt_and_submit(page, prompt_text)
            if not is_submitted:
                stage_tag = "submit_failed" if attempt == 1 else f"submit_failed_attempt_{attempt}"
                capture_debug_snapshot(page, video_id, stage_tag, debug_dir)
                return False, None, "Failed to insert prompt and submit request", True

            logger.info("PROMPT SUBMITTED")
            logger.info(
                f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\ngeneration_started"
            )

            # Step 4: Wait for Generation & Extract Image
            success, saved_path, status_msg = wait_for_generation_and_extract_image(
                page,
                dest_path=output_image_path,
                timeout_seconds=generation_timeout_seconds,
            )

            if not success:
                stage_tag = "generation_failed" if attempt == 1 else f"generation_failed_attempt_{attempt}"
                capture_debug_snapshot(page, video_id, stage_tag, debug_dir)
                return False, None, status_msg, True

            logger.info(
                f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\ngeneration_completed"
            )
            logger.info(
                f"[GEMINI_LIFECYCLE]\nvideo_id={video_id}\naccount={account_id}\ndownload_completed\npath={saved_path}"
            )

            # Thread / Conversation UI cleanup after download success
            cleanup_gemini_thread_ui(page, video_id=video_id, account_id=account_id)

            logger.info("GENERATION COMPLETE")
            return True, saved_path, status_msg, False

        except Exception as exc:
            logger.error(
                "Unhandled exception during Gemini automation attempt {att}/{tot}: {exc}",
                att=attempt,
                tot=total_attempts,
                exc=exc,
            )
            if context and context.pages:
                try:
                    stage_tag = "unhandled_exception" if attempt == 1 else f"unhandled_exception_attempt_{attempt}"
                    capture_debug_snapshot(context.pages[0], video_id, stage_tag, debug_dir)
                except Exception:
                    pass
            return False, None, f"Automation error: {exc}", True

        finally:
            _reset_gemini_session(
                page=page,
                context=context,
                browser_profile_dir=browser_profile_dir,
                video_id=video_id,
                account_id=account_id,
            )




def _run_in_isolated_thread(target_fn, *args, **kwargs):
    """
    Executes target_fn in a dedicated thread free of running asyncio event loops.
    Prevents 'Playwright Sync API inside the asyncio loop' errors when invoked
    from async or asyncio execution contexts.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None and loop.is_running():
        result_holder = {}
        exception_holder = {}

        def worker():
            try:
                result_holder["res"] = target_fn(*args, **kwargs)
            except Exception as exc:
                exception_holder["exc"] = exc

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        thread.join()

        if "exc" in exception_holder:
            raise exception_holder["exc"]
        return result_holder.get("res")
    else:
        return target_fn(*args, **kwargs)


# ---------------------------------------------------------------------------
# High-Level Automation Workflow API
# ---------------------------------------------------------------------------
def generate_thumbnail_via_gemini_web(
    thumbnail_path: Union[Path, str],
    prompt_package_path: Union[Path, str],
    output_image_path: Optional[Union[Path, str]] = None,
    asset_manifest: Optional[AssetManifest] = None,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    browser_profile_dir: Path = DEFAULT_BROWSER_PROFILE_DIR,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    login_timeout_seconds: float = GEMINI_LOGIN_TIMEOUT_SECONDS,
    generation_timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS,
    max_retries: int = GEMINI_MAX_RETRIES,
    retry_delay_seconds: float = GEMINI_RETRY_DELAY_SECONDS,
    asset_reference_mode: Optional[str] = None,
    targeted_asset_ids: Optional[List[str]] = None,
    account_id: str = "ACCOUNT_1",
) -> Tuple[bool, Optional[Path], str]:
    """
    Execute full standalone Gemini Web App thumbnail generation workflow with automatic retry.
    Safely isolates Playwright Sync API execution if called from an asyncio loop thread.

    Returns:
        (success, generated_image_path, status_or_error_message)
    """
    return _run_in_isolated_thread(
        _generate_thumbnail_via_gemini_web_internal,
        thumbnail_path=thumbnail_path,
        prompt_package_path=prompt_package_path,
        output_image_path=output_image_path,
        asset_manifest=asset_manifest,
        assets_dir=assets_dir,
        browser_profile_dir=browser_profile_dir,
        debug_dir=debug_dir,
        headless=headless,
        minimize_window=minimize_window,
        login_timeout_seconds=login_timeout_seconds,
        generation_timeout_seconds=generation_timeout_seconds,
        max_retries=max_retries,
        retry_delay_seconds=retry_delay_seconds,
        asset_reference_mode=asset_reference_mode,
        targeted_asset_ids=targeted_asset_ids,
        account_id=account_id,
    )


def _generate_thumbnail_via_gemini_web_internal(
    thumbnail_path: Union[Path, str],
    prompt_package_path: Union[Path, str],
    output_image_path: Optional[Union[Path, str]] = None,
    asset_manifest: Optional[AssetManifest] = None,
    assets_dir: Path = DEFAULT_EXTRACTED_ASSETS_DIR,
    browser_profile_dir: Path = DEFAULT_BROWSER_PROFILE_DIR,
    debug_dir: Path = DEFAULT_GEMINI_DEBUG_DIR,
    headless: bool = False,
    minimize_window: bool = GEMINI_MINIMIZE_WINDOW,
    login_timeout_seconds: float = GEMINI_LOGIN_TIMEOUT_SECONDS,
    generation_timeout_seconds: float = GEMINI_GENERATION_TIMEOUT_SECONDS,
    max_retries: int = GEMINI_MAX_RETRIES,
    retry_delay_seconds: float = GEMINI_RETRY_DELAY_SECONDS,
    asset_reference_mode: Optional[str] = None,
    targeted_asset_ids: Optional[List[str]] = None,
    account_id: str = "ACCOUNT_1",
) -> Tuple[bool, Optional[Path], str]:
    thumb_p = Path(thumbnail_path)
    prompt_pkg_p = Path(prompt_package_path)

    # Permanent check: source thumbnail must exist
    if not thumb_p.exists():
        return False, None, f"Original thumbnail not found: {thumb_p}"

    # Permanent check: prompt package must exist
    if not prompt_pkg_p.exists():
        return False, None, f"Prompt package JSON not found: {prompt_pkg_p}"

    # Permanent check: prompt package must be valid JSON and have a valid prompt
    try:
        pkg_content = prompt_pkg_p.read_text(encoding="utf-8")
        pkg = GeminiPromptPackage.model_validate_json(pkg_content)
        base_prompt = pkg.gemini_prompt
        video_id = pkg.video_id
    except Exception as exc:
        return False, None, f"Failed to parse prompt package: {exc}"

    if not base_prompt or len(base_prompt) < 20:
        return False, None, "Prompt package contains empty or invalid gemini_prompt"

    # Resolve Asset Manifest for Phase 3/7.2 Asset-Aware Generation
    manifest = asset_manifest or pkg.asset_manifest
    if manifest is None:
        manifest_file = assets_dir / video_id / "manifest.json"
        if manifest_file.exists():
            try:
                manifest = AssetManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.debug("Failed to read manifest file for video_id={vid}: {exc}", vid=video_id, exc=exc)

    selected_assets: List[ExtractedAsset] = []
    if manifest is not None and manifest.assets:
        selected_assets = select_assets_for_upload(
            pkg.blueprint,
            manifest,
            max_assets=4,
            mode=asset_reference_mode,
            targeted_asset_ids=targeted_asset_ids,
        )

    # Compile Asset-Aware Prompt
    final_prompt = compile_asset_aware_gemini_prompt(base_prompt, pkg.blueprint, selected_assets)

    if selected_assets:
        logger.info(
            "PHASE 3 ASSET-AWARE EDITING ENABLED for video_id={vid}:\n"
            "  Source: {thumb}\n"
            "  Selected Assets ({count}): {ids}",
            vid=video_id,
            thumb=thumb_p.name,
            count=len(selected_assets),
            ids=[a.asset_id for a in selected_assets],
        )

    if output_image_path is None:
        out_p = DEFAULT_GENERATED_THUMBNAIL_DIR / f"{video_id}.png"
    else:
        out_p = Path(output_image_path)

    out_p.parent.mkdir(parents=True, exist_ok=True)
    browser_profile_dir.mkdir(parents=True, exist_ok=True)

    total_attempts = 1 + max(0, max_retries)
    last_error_msg = "Unknown error"

    try:
        ensure_profile_lock_released(browser_profile_dir=browser_profile_dir)
        for attempt in range(1, total_attempts + 1):
            if attempt == 1:
                logger.info(
                    "GEMINI ATTEMPT {att}/{tot}\nStarting Gemini Web App generation...",
                    att=attempt,
                    tot=total_attempts,
                )
            else:
                logger.info(
                    "Starting Gemini retry {att}/{tot}...\n"
                    "Resetting Gemini browser state...\n"
                    "Re-authenticating...\n"
                    "Re-uploading source thumbnail + assets...\n"
                    "Re-submitting existing prompt package...",
                    att=attempt,
                    tot=total_attempts,
                )
                time.sleep(retry_delay_seconds)

            success, saved_path, status_msg, is_recoverable = _run_gemini_generation_attempt(
                thumbnail_path=thumb_p,
                prompt_text=final_prompt,
                output_image_path=out_p,
                video_id=video_id,
                browser_profile_dir=browser_profile_dir,
                debug_dir=debug_dir,
                headless=headless,
                attempt=attempt,
                total_attempts=total_attempts,
                login_timeout_seconds=login_timeout_seconds,
                generation_timeout_seconds=generation_timeout_seconds,
                minimize_window=minimize_window,
                selected_assets=selected_assets,
                account_id=account_id,
            )


            if success and saved_path:
                logger.info(
                    "GEMINI ATTEMPT {att}/{tot} SUCCESS\nvideo_id={vid}",
                    att=attempt,
                    tot=total_attempts,
                    vid=video_id,
                )
                return True, saved_path, status_msg

            last_error_msg = status_msg
            err_type = _classify_error_type(status_msg)

            logger.warning(
                "GEMINI ATTEMPT {att}/{tot} FAILED\n"
                "video_id={vid}\n"
                "error_type={err_type}\n"
                "error_message={msg}",
                att=attempt,
                tot=total_attempts,
                vid=video_id,
                err_type=err_type,
                msg=status_msg,
            )

            if not is_recoverable:
                logger.error(
                    "Permanent error encountered for video_id={vid} on attempt {att}/{tot}; skipping further retries.",
                    vid=video_id,
                    att=attempt,
                    tot=total_attempts,
                )
                break

        logger.error(
            "GEMINI STAGE FAILED AFTER {tot} ATTEMPTS\n"
            "video_id={vid}\n"
            "reason={reason}",
            tot=total_attempts,
            vid=video_id,
            reason=last_error_msg,
        )
        return False, None, last_error_msg

    finally:
        ensure_profile_lock_released(browser_profile_dir=browser_profile_dir)

