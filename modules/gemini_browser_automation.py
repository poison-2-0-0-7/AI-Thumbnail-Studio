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

import base64
import datetime
import os
import sys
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

# Configure logger sink
try:
    GEMINI_AUTOMATION_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    logger.add(GEMINI_AUTOMATION_LOG_PATH, rotation="10 MB", level="DEBUG")
except Exception:
    pass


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
    # 1. If any signed-out elements are visible, return False
    for selector in SIGNED_OUT_SELECTORS:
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
        for s in ['button:has-text("Sign in")', 'div.signed-out-buttons']:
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
    logger.info(
        "SOURCE:\n  {src}\nSELECTED ASSETS ({count}):",
        src=thumbnail_path.name,
        count=len(file_paths) - 1,
    )
    for i, p_str in enumerate(resolved_paths, start=1):
        aid = asset_id_map.get(p_str, "asset")
        logger.info("  UPLOADING {i}/{tot}: {aid} ({path})", i=i, tot=len(resolved_paths), aid=aid, path=p_str)

    # Strategy 1: Direct hidden or visible input[type="file"] with multi-file list
    for selector in FILE_INPUT_SELECTORS:
        try:
            file_input = page.locator(selector).first
            if file_input.count() > 0:
                file_input.set_input_files(resolved_paths)
                logger.debug("Attached {count} files via file input: {sel}", count=len(resolved_paths), sel=selector)
                time.sleep(3.0)
                uploaded_ids = list(asset_id_map.values())
                logger.info("ALL REQUIRED ASSETS UPLOADED ({tot}/{tot})", tot=len(uploaded_ids))
                return True, uploaded_ids, []
        except Exception as exc:
            logger.debug("Strategy 1 ({sel}) attempt note: {exc}", sel=selector, exc=exc)

    # Strategy 2: Click "+" / "Upload & tools" button, then trigger file chooser or input
    for btn_sel in FILE_PICKER_BUTTON_SELECTORS:
        try:
            btn = page.locator(btn_sel).first
            if btn.is_visible(timeout=1500):
                btn.click()
                time.sleep(1.0)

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
                        if item.is_visible(timeout=1500):
                            with page.expect_file_chooser(timeout=5000) as fc_info:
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
        input_locator.click()
        time.sleep(0.5)

        # Use keyboard insert_text for rich contenteditable divs
        page.keyboard.insert_text(prompt_text)
        time.sleep(1.0)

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
            logger.info("Clicked Gemini send button.")
        else:
            logger.debug("Send button not immediately clickable; pressing Enter...")
            page.keyboard.press("Enter")

        time.sleep(3.0)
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
    """
    logger.info("Waiting for Gemini to complete image generation (timeout={to}s)...", to=timeout_seconds)
    t_start = time.time()
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    # Initial wait for generation to begin
    time.sleep(5.0)

    # State loop
    image_element = None
    while time.time() - t_start < timeout_seconds:
        # 1. Check for error alerts
        try:
            alert = page.locator('div[role="alert"]').first
            if alert.is_visible(timeout=500):
                text = alert.inner_text()
                if "error" in text.lower() or "can't" in text.lower() or "unable" in text.lower():
                    return False, None, f"Gemini error response: {text}"
        except Exception:
            pass

        # 2. Check if still actively generating
        is_generating = False
        for selector in GENERATING_INDICATOR_SELECTORS:
            try:
                if page.locator(selector).first.is_visible(timeout=500):
                    is_generating = True
                    break
            except Exception:
                pass

        # 3. Check for generated image
        for selector in GENERATED_IMAGE_SELECTORS:
            try:
                imgs = page.locator(selector)
                count = imgs.count()
                if count > 0:
                    last_img = imgs.nth(count - 1)
                    if last_img.is_visible(timeout=500):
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
                            if not is_generating:
                                logger.info("Found generated thumbnail element in DOM: {src}", src=src[:80])
                                break
            except Exception:
                pass

        if image_element is not None and not is_generating:
            # Generation complete!
            break

        time.sleep(3.0)

    if image_element is None:
        return False, None, f"Image generation timed out after {int(timeout_seconds)}s"

    # Extraction Strategy A: Try clicking Download button
    logger.info("Attempting full-resolution image download...")
    try:
        # Hover over image to reveal action overlay
        image_element.hover()
        time.sleep(1.0)

        for selector in DOWNLOAD_BUTTON_SELECTORS:
            try:
                dl_btn = page.locator(selector).first
                if dl_btn.is_visible(timeout=2000):
                    with page.expect_download(timeout=10000) as download_info:
                        dl_btn.click()
                    download = download_info.value
                    download.save_as(str(dest_path))
                    is_valid, val_msg = validate_downloaded_image(dest_path)
                    if is_valid:
                        logger.info("Downloaded full resolution image via download button: {path}", path=dest_path)
                        return True, dest_path, "Downloaded via Gemini download control"
            except Exception as exc:
                logger.debug("Download button strategy note ({sel}): {exc}", sel=selector, exc=exc)
    except Exception as exc:
        logger.debug("Hover/download strategy exception: {exc}", exc=exc)

    # Extraction Strategy B: DOM Blob / Source Fetch
    logger.info("Falling back to DOM image source extraction...")
    try:
        src = image_element.get_attribute("src")
        if not src:
            return False, None, "Generated image element has no src attribute"

        if src.startswith("data:image"):
            # Base64 data URL
            header, encoded = src.split(",", 1)
            img_bytes = base64.b64decode(encoded)
            dest_path.write_bytes(img_bytes)
        else:
            # Fetch blob from browser session context
            base64_data = page.evaluate(
                """async (imgUrl) => {
                    const response = await fetch(imgUrl);
                    const blob = await response.blob();
                    return new Promise((resolve) => {
                        const reader = new FileReader();
                        reader.onloadend = () => resolve(reader.result);
                        reader.readAsDataURL(blob);
                    });
                }""",
                src,
            )
            if base64_data and "," in base64_data:
                _, encoded = base64_data.split(",", 1)
                img_bytes = base64.b64decode(encoded)
                dest_path.write_bytes(img_bytes)
            else:
                return False, None, "Failed to retrieve image blob from browser context"

        is_valid, val_msg = validate_downloaded_image(dest_path)
        if is_valid:
            logger.info("Extracted image via DOM source: {path}", path=dest_path)
            return True, dest_path, "Extracted via DOM blob source"
        else:
            return False, None, f"Extracted image failed validation: {val_msg}"

    except Exception as exc:
        logger.error("DOM image extraction failed: {exc}", exc=exc)
        return False, None, f"Image extraction failed: {exc}"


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


def _reset_gemini_session(page: Any = None, context: Any = None) -> None:
    """
    Safely close and clean up browser context / page between generation attempts.
    """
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

    context = None
    with sync_playwright() as p:
        try:
            try:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(browser_profile_dir),
                    headless=headless,
                    channel="chrome",
                    args=launch_args,
                    ignore_default_args=["--enable-automation"],
                    no_viewport=True,
                )
                logger.info(
                    "Attempt {att}/{tot}: Launched persistent browser using system Chrome channel.",
                    att=attempt,
                    tot=total_attempts,
                )
            except Exception as exc:
                logger.warning(
                    "Attempt {att}/{tot}: Could not launch Chrome channel ({exc}), falling back to bundled Chromium...",
                    att=attempt,
                    tot=total_attempts,
                    exc=exc,
                )
                try:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(browser_profile_dir),
                        headless=headless,
                        args=launch_args,
                        ignore_default_args=["--enable-automation"],
                        viewport={"width": 1366, "height": 850},
                    )
                    logger.info(
                        "Attempt {att}/{tot}: Launched persistent browser using bundled Chromium.",
                        att=attempt,
                        tot=total_attempts,
                    )
                except Exception as final_exc:
                    return False, None, f"Failed to launch browser: {final_exc}", True

            # Minimize automation window immediately after launch on Windows
            if minimize_window and sys.platform == "win32":
                time.sleep(0.3)
                minimize_browser_window_windows(browser_profile_dir)

            page = context.pages[0] if context.pages else context.new_page()
            logger.info(
                "Attempt {att}/{tot}: Navigating to Gemini Web: {url}",
                att=attempt,
                tot=total_attempts,
                url=GEMINI_WEB_URL,
            )
            page.goto(GEMINI_WEB_URL, timeout=60000, wait_until="domcontentloaded")
            time.sleep(3.0)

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
            _reset_gemini_session(context=context)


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
) -> Tuple[bool, Optional[Path], str]:
    """
    Execute full standalone Gemini Web App thumbnail generation workflow with automatic retry.

    Phase 3: Asset-aware editing combines the original source thumbnail with real extracted
    source assets (crops/segmentations) and an asset-mapped compiled prompt.

    Returns:
        (success, generated_image_path, status_or_error_message)
    """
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

    # Resolve Asset Manifest for Phase 3 Asset-Aware Generation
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
        selected_assets = select_assets_for_upload(pkg.blueprint, manifest, max_assets=4)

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
