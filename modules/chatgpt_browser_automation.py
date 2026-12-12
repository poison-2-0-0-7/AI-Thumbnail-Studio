"""
chatgpt_browser_automation.py
=============================

Browser UI automation adapter for ChatGPT Web (chatgpt.com) using Playwright.
Used exclusively as a creative fallback when Gemini Web explicitly refuses
or fails a thumbnail generation request.

Key Capabilities:
- Dedicated persistent browser profile (data/browser_profiles/chatgpt_default).
- Strict concurrency bounding (MAX_CONCURRENT_CHATGPT_GENERATIONS = 1).
- Canonical image-generation prompt formatting for ChatGPT DALL-E 3 engine.
- Attachment upload progress synchronization & composer verification.
- State-based generation completion, refusal, and error detection.
- Bounded transient failure retry with clean session reset.
- Automatic, multi-worker-safe OS window minimization.
- Full-resolution generated image extraction & validation.
- Comprehensive failure diagnostics (screenshots & HTML snapshots).

Guarantees:
- Zero external API key dependencies.
- Never stores or automates user passwords.
- Pure browser UI automation using authenticated session.
- Completely isolated from Gemini browser sessions.
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from loguru import logger
from PIL import Image, UnidentifiedImageError

from modules.config import (
    CHATGPT_AUTOMATION_LOG_PATH,
    CHATGPT_GENERATION_TIMEOUT_SECONDS,
    CHATGPT_SEMAPHORE,
    CHATGPT_WEB_URL,
    DEFAULT_CHATGPT_BROWSER_PROFILE_DIR,
    DEFAULT_CHATGPT_DEBUG_DIR,
    MIN_GENERATED_IMAGE_SIZE_BYTES,
)
from modules.logging_config import setup_process_safe_logger
from modules.models import GeminiPromptPackage
from modules.window_management import (
    get_profile_processes,
    minimize_automation_window,
)

# Configure process-safe logger sink
setup_process_safe_logger(
    CHATGPT_AUTOMATION_LOG_PATH,
    sink_key="chatgpt_browser_automation",
    rotation="10 MB",
    retention="30 days",
    level="DEBUG",
    filter_fn=lambda record: "chatgpt" in record["name"] or "chatgpt" in record["file"].name,
)

# ---------------------------------------------------------------------------
# Selectors for ChatGPT Web UI
# ---------------------------------------------------------------------------

CHATGPT_PROMPT_INPUT_SELECTORS: List[str] = [
    "#prompt-textarea",
    "div#prompt-textarea",
    "div[contenteditable='true'][data-placeholder*='Message']",
    "div[contenteditable='true'][data-placeholder*='Ask']",
    "div[contenteditable='true']",
    "textarea[data-id='root']",
    "textarea",
]

CHATGPT_SEND_BUTTON_SELECTORS: List[str] = [
    "button[data-testid='send-button']",
    "button[aria-label*='Send prompt']",
    "button[aria-label*='Send message']",
    "button[aria-label*='Send']",
    "button:has-text('Send')",
]

CHATGPT_ATTACH_BUTTON_SELECTORS: List[str] = [
    "input[data-testid='upload-photos-input']",
    "input[data-testid='upload-media-input']",
    "button[data-testid='composer-plus-btn']",
    "button[data-testid='attach-button']",
    "button[aria-label*='Add files' i]",
    "button[aria-label*='Attach' i]",
    "button[aria-label*='Upload' i]",
    "input[type='file']",
]

CHATGPT_GENERATED_IMAGE_SELECTORS: List[str] = [
    "article[data-testid*='conversation-turn-assistant'] img[src*='dalle']",
    "article[data-testid*='conversation-turn-assistant'] img[src*='oaidalleapiprodscus']",
    "article[data-testid*='conversation-turn-assistant'] img[alt*='Generated image']",
    "article[data-testid*='conversation-turn-assistant'] div[data-testid*='image'] img",
    "article[data-testid*='conversation-turn-assistant'] img",
    "div[data-message-author-role='assistant'] img",
    "img[alt*='Generated image']",
    "img[src*='dalle']",
    "img[src*='oaidalleapiprodscus']",
    "div[data-testid*='image'] img",
]

# Policy refusals (public figure, content policy, safety guidelines)
CHATGPT_REFUSAL_KEYWORDS: List[str] = [
    "can't generate images of",
    "cannot generate images of",
    "can't create images of",
    "cannot create images of",
    "can't depict",
    "cannot depict",
    "public figures",
    "public figure",
    "against our content policy",
    "against our usage policies",
    "violates our content policy",
    "safety guidelines",
    "i can't help with that",
    "i cannot help with that",
    "i cannot fulfill this request",
    "i can't fulfill this request",
]

# Operational / tool execution errors
CHATGPT_ERROR_KEYWORDS: List[str] = [
    "wasn't able to generate the image",
    "was unable to generate the image",
    "unable to generate an image",
    "unable to generate the image",
    "unable to create an image",
    "unable to create the image",
    "error on my side",
    "error on our side",
    "failed to generate the image",
    "failed to generate an image",
    "an error occurred while generating",
    "something went wrong while generating",
    "error generating the image",
    "couldn't generate the image",
    "could not generate the image",
    "image generation failed",
    "dall-e encountered an error",
    "dall-e is currently unavailable",
    "try again later",
]


def ensure_chatgpt_profile_lock_released(
    browser_profile_dir: Union[Path, str],
    timeout_seconds: float = 8.0,
) -> bool:
    """
    Verify and enforce that no lingering processes hold `browser_profile_dir`,
    and that Chromium profile lockfiles are released and accessible.
    """
    pdir = Path(browser_profile_dir)
    if not pdir.exists():
        return True

    t0 = time.time()
    while time.time() - t0 < timeout_seconds:
        procs = get_profile_processes(pdir)
        if not procs:
            break
        for proc in procs:
            try:
                proc.terminate()
            except Exception:
                pass
        time.sleep(0.5)

    # Force kill any remaining lingering processes
    for proc in get_profile_processes(pdir):
        try:
            proc.kill()
        except Exception:
            pass

    # Clean lockfiles
    for lock_name in ("lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie"):
        lock_path = pdir / lock_name
        if lock_path.exists():
            try:
                if lock_path.is_dir():
                    import shutil
                    shutil.rmtree(lock_path, ignore_errors=True)
                else:
                    lock_path.unlink(missing_ok=True)
                logger.debug(f"[CHATGPT_BROWSER] Removed stale lock file: {lock_path}")
            except Exception as e:
                logger.debug(f"[CHATGPT_BROWSER] Lock remove note: {e}")
    return True


# Backward compatibility alias
minimize_chatgpt_browser_window_windows = minimize_automation_window


def capture_chatgpt_debug_snapshot(page: Any, video_id: str, stage_tag: str, debug_dir: Optional[Path] = None) -> None:
    """Captures a debug screenshot and HTML snapshot for forensic analysis."""
    eff_debug_dir = Path(debug_dir) if debug_dir else DEFAULT_CHATGPT_DEBUG_DIR
    eff_debug_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    screenshot_path = eff_debug_dir / f"{video_id}_{stage_tag}_{ts}.png"
    html_path = eff_debug_dir / f"{video_id}_{stage_tag}_{ts}.html"

    try:
        if page:
            page.screenshot(path=str(screenshot_path), full_page=True)
            logger.debug(f"[CHATGPT_BROWSER] Captured debug screenshot: {screenshot_path}")
    except Exception as exc:
        logger.warning(f"[CHATGPT_BROWSER] Screenshot capture failed: {exc}")

    try:
        if page:
            html_content = page.content()
            html_path.write_text(html_content, encoding="utf-8", errors="replace")
            logger.debug(f"[CHATGPT_BROWSER] Captured debug HTML snapshot: {html_path}")
    except Exception as exc:
        logger.warning(f"[CHATGPT_BROWSER] HTML snapshot capture failed: {exc}")


def format_chatgpt_fallback_prompt(
    prompt_text: str,
    video_title: str = "",
    is_pass2: bool = False,
) -> str:
    """
    Formats a thumbnail generation prompt specifically optimized for ChatGPT's image generator (DALL-E 3).
    Ensures explicit imperative directive while preserving all semantic, photorealism, and one-hook constraints.
    """
    clean_prompt = prompt_text.strip()
    if clean_prompt.startswith("Generate a high-quality 16:9") or clean_prompt.startswith("Create a high-quality 16:9"):
        return clean_prompt

    if is_pass2:
        prefix = (
            f"Generate a high-quality 16:9 finished YouTube thumbnail image for the video title: '{video_title}'.\n"
            "Use the attached reference image(s) as the visual foundation. Follow these exact instructions:\n\n"
        )
    else:
        prefix = (
            f"Generate a high-quality 16:9 YouTube thumbnail image for the video title: '{video_title}'.\n"
            "Recreate and elevate the visual design from the attached reference image. Follow these exact instructions:\n\n"
        )

    return prefix + clean_prompt


def _extract_prompt_text(prompt_package_path: Union[Path, str]) -> str:
    """Extracts canonical generator prompt text from the prompt package."""
    p_path = Path(prompt_package_path)
    if not p_path.exists():
        raise FileNotFoundError(f"Prompt package not found at {p_path}")

    raw_data = json.loads(p_path.read_text(encoding="utf-8"))
    # Priority order: visual_prompt -> recreation_prompt -> gemini_prompt -> raw_prompt
    if "visual_prompt" in raw_data and raw_data["visual_prompt"]:
        return str(raw_data["visual_prompt"])
    if "recreation_prompt" in raw_data and raw_data["recreation_prompt"]:
        return str(raw_data["recreation_prompt"])
    if "gemini_prompt" in raw_data and raw_data["gemini_prompt"]:
        return str(raw_data["gemini_prompt"])
    if "universal_prompt" in raw_data and raw_data["universal_prompt"]:
        return str(raw_data["universal_prompt"])
    if "compiled_prompt" in raw_data and raw_data["compiled_prompt"]:
        return str(raw_data["compiled_prompt"])
    if "raw_prompt" in raw_data and raw_data["raw_prompt"]:
        return str(raw_data["raw_prompt"])
    raise ValueError(f"No usable prompt found in prompt package at {p_path}")


def generate_thumbnail_via_chatgpt_web(
    thumbnail_path: Union[Path, str],
    prompt_package_path: Union[Path, str],
    output_image_path: Union[Path, str],
    browser_profile_dir: Optional[Union[Path, str]] = None,
    debug_dir: Optional[Union[Path, str]] = None,
    headless: bool = False,
    minimize_window: bool = True,
    max_retries: int = 1,
    timeout_seconds: float = CHATGPT_GENERATION_TIMEOUT_SECONDS,
    additional_image_paths: Optional[List[Union[Path, str]]] = None,
) -> Tuple[bool, Optional[Path], str]:
    """
    Generates a thumbnail redesign via ChatGPT Web application using Playwright browser automation
    with bounded retry handling and guaranteed window minimization.

    Returns:
        (success_boolean, output_image_path_or_None, status_or_error_message)
    """
    thumb_path = Path(thumbnail_path).resolve()
    out_path = Path(output_image_path).resolve()
    eff_profile_dir = Path(browser_profile_dir).resolve() if browser_profile_dir else DEFAULT_CHATGPT_BROWSER_PROFILE_DIR.resolve()
    eff_debug_dir = Path(debug_dir).resolve() if debug_dir else DEFAULT_CHATGPT_DEBUG_DIR.resolve()

    if not thumb_path.exists():
        return False, None, f"Source thumbnail image does not exist: {thumb_path}"

    video_id = thumb_path.stem
    try:
        pkg_meta = json.loads(Path(prompt_package_path).read_text(encoding="utf-8"))
        if isinstance(pkg_meta, dict) and pkg_meta.get("video_id"):
            video_id = str(pkg_meta["video_id"]).strip()
    except Exception:
        pkg_meta = {}

    from modules.gemini_submission_ledger import authorize_gemini_submission
    qa_hint = out_path.parent if out_path.parent.name == video_id else None
    auth_res = authorize_gemini_submission(video_id=video_id, qa_dir=qa_hint, allow_artifact_recovery=False)
    if auth_res.is_policy_blocked:
        logger.warning(f"[TAI][CHATGPT_WEB][POLICY_INTERLOCK][{video_id}] {auth_res.reason}")
        return False, None, auth_res.reason

    try:
        raw_prompt = _extract_prompt_text(prompt_package_path)
    except Exception as exc:
        return False, None, f"Failed to extract prompt from package: {exc}"

    # Format prompt for ChatGPT image generation compatibility
    try:
        pkg_data = json.loads(Path(prompt_package_path).read_text(encoding="utf-8"))
        video_title = pkg_data.get("video_title", "")
        is_p2 = "pass2" in str(prompt_package_path).lower() or bool(additional_image_paths)
    except Exception:
        video_title = ""
        is_p2 = bool(additional_image_paths)

    effective_prompt = format_chatgpt_fallback_prompt(raw_prompt, video_title=video_title, is_pass2=is_p2)

    logger.info(
        f"\n[TAI][CHATGPT_WEB][START]\nvideo_id={video_id}\nprofile={eff_profile_dir}\nheadless={headless}"
    )

    total_attempts = 1 + max(0, max_retries)
    last_error_msg = "Unknown error"

    # Enforce strict bounded concurrency for ChatGPT Web
    try:
        with CHATGPT_SEMAPHORE:
            for attempt in range(1, total_attempts + 1):
                t_start = time.perf_counter()
                if attempt > 1:
                    logger.info(
                        f"[TAI][CHATGPT_WEB] Starting retry attempt {attempt}/{total_attempts} for {video_id}..."
                    )
                    time.sleep(3.0)

                try:
                    success, path, msg = _execute_chatgpt_generation(
                        video_id=video_id,
                        thumb_path=thumb_path,
                        prompt_text=effective_prompt,
                        out_path=out_path,
                        profile_dir=eff_profile_dir,
                        debug_dir=eff_debug_dir,
                        headless=headless,
                        minimize_window=minimize_window,
                        timeout_seconds=timeout_seconds,
                        t_start=t_start,
                        additional_image_paths=additional_image_paths,
                    )

                    if success and path and path.exists():
                        return True, path, "SUCCESS"

                    last_error_msg = msg
                    # If explicit refusal (public figure / policy), do not retry
                    if "GENERATION_REFUSED" in msg:
                        logger.warning(f"[TAI][CHATGPT_WEB] Permanent policy refusal on attempt {attempt}; skipping retries.")
                        break

                except Exception as exc:
                    elapsed = round(time.perf_counter() - t_start, 2)
                    logger.error(f"[TAI][CHATGPT_WEB] Attempt {attempt} exception for {video_id} after {elapsed}s: {exc}")
                    last_error_msg = f"ChatGPT Web exception: {exc}"

            return False, None, last_error_msg
    finally:
        if minimize_window and sys.platform == "win32":
            try:
                minimize_automation_window(eff_profile_dir)
            except Exception:
                pass


def _execute_chatgpt_generation(
    video_id: str,
    thumb_path: Path,
    prompt_text: str,
    out_path: Path,
    profile_dir: Path,
    debug_dir: Path,
    headless: bool,
    minimize_window: bool,
    timeout_seconds: float,
    t_start: float,
    additional_image_paths: Optional[List[Union[Path, str]]] = None,
) -> Tuple[bool, Optional[Path], str]:
    """Internal execution flow for ChatGPT Web generation under Playwright."""
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_chatgpt_profile_lock_released(profile_dir)

    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    ignore_default_args = []
    use_no_sandbox = (sys.platform != "win32") or (os.getenv("TAI_NO_SANDBOX") == "1")
    if use_no_sandbox:
        launch_args.append("--no-sandbox")
    else:
        ignore_default_args.append("--no-sandbox")

    if minimize_window:
        launch_args.append("--start-minimized")

    with sync_playwright() as p:
        context = None
        page = None
        try:
            try:
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=headless,
                    channel="chrome",
                    args=launch_args,
                    ignore_default_args=ignore_default_args,
                    no_viewport=True,
                )
            except Exception as exc:
                logger.debug(f"[CHATGPT_BROWSER] System Chrome channel unavailable ({exc}); falling back to Chromium...")
                ensure_chatgpt_profile_lock_released(profile_dir)
                context = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=headless,
                    args=launch_args,
                    ignore_default_args=ignore_default_args,
                    viewport={"width": 1366, "height": 850},
                )

            page = context.pages[0] if context.pages else context.new_page()

            if minimize_window and sys.platform == "win32":
                time.sleep(0.3)
                minimize_automation_window(profile_dir)

            logger.info(f"[TAI][CHATGPT_WEB] Opening {CHATGPT_WEB_URL}")
            page.goto(CHATGPT_WEB_URL, timeout=45000, wait_until="domcontentloaded")
            time.sleep(2.0)

            if minimize_window and sys.platform == "win32":
                minimize_automation_window(profile_dir)

            # Step 1: Record pre-existing assistant images & upload source thumbnail + any additional images
            preexisting_srcs = _get_existing_image_srcs(page)
            all_upload_paths = [thumb_path]
            if additional_image_paths:
                for add_p in additional_image_paths:
                    ap = Path(add_p).resolve()
                    if ap.exists() and ap not in all_upload_paths:
                        all_upload_paths.append(ap)

            upload_success = _upload_source_thumbnail(page, all_upload_paths)
            if not upload_success:
                capture_chatgpt_debug_snapshot(page, video_id, "upload_failed", debug_dir)
                return False, None, "Failed to upload source thumbnail to ChatGPT Web"

            # Update baseline to include uploaded user attachment
            preexisting_srcs.update(_get_existing_image_srcs(page))

            # Step 2: Insert Prompt & Submit
            submit_success = _insert_prompt_and_submit(page, prompt_text)
            if not submit_success:
                capture_chatgpt_debug_snapshot(page, video_id, "submit_failed", debug_dir)
                return False, None, "Failed to submit prompt to ChatGPT Web"

            # Step 3: Wait for Generation / Detect Refusal / Extract Image
            success, gen_path, gen_msg = _wait_for_chatgpt_image(
                page=page,
                video_id=video_id,
                output_image_path=out_path,
                timeout_seconds=timeout_seconds,
                debug_dir=debug_dir,
                source_thumbnail_path=thumb_path,
                preexisting_srcs=preexisting_srcs,
            )

            elapsed = round(time.perf_counter() - t_start, 2)
            if success and gen_path and gen_path.exists():
                logger.info(
                    f"\n[TAI][CHATGPT_WEB][COMPLETE]\nvideo_id={video_id}\nelapsed={elapsed}s\noutput={gen_path}"
                )
                return True, gen_path, "SUCCESS"
            else:
                if "GENERATION_REFUSED" in gen_msg:
                    logger.warning(
                        f"\n[TAI][CHATGPT_WEB][REFUSAL]\nvideo_id={video_id}\nreason={gen_msg}"
                    )
                return False, None, gen_msg

        except Exception as exc:
            capture_chatgpt_debug_snapshot(page, video_id, "exception", debug_dir)
            return False, None, f"ChatGPT Web generation failed: {exc}"
        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass
            # Guaranteed multi-worker-safe window minimization after session close
            if minimize_window and sys.platform == "win32":
                minimize_automation_window(profile_dir)


def _upload_source_thumbnail(page: Any, thumb_path: Union[Path, str, List[Union[Path, str]]]) -> bool:
    """Uploads the source thumbnail image(s) to ChatGPT Web and synchronizes until ready."""
    if isinstance(thumb_path, (list, tuple)):
        resolved_paths = [str(Path(p).resolve()) for p in thumb_path]
    else:
        resolved_paths = [str(Path(thumb_path).resolve())]

    logger.debug(f"[CHATGPT_BROWSER] Uploading {len(resolved_paths)} file(s): {resolved_paths}")

    uploaded = False
    # Strategy 1: Direct file input
    for sel in [
        "input[data-testid='upload-photos-input']",
        "input[data-testid='upload-media-input']",
        "input[type='file'][accept*='image']",
        "input[type='file']",
        "input.file-input",
    ]:
        try:
            file_input = page.locator(sel).first
            if file_input.count() > 0:
                file_input.set_input_files(resolved_paths, timeout=5000)
                logger.debug(f"[CHATGPT_BROWSER] Attached file via direct input: {sel}")
                uploaded = True
                break
        except Exception as e:
            logger.debug(f"[CHATGPT_BROWSER] Direct input attempt failed ({sel}): {e}")

    # Strategy 2: Click attach button and set file chooser
    if not uploaded:
        for btn_sel in CHATGPT_ATTACH_BUTTON_SELECTORS:
            if btn_sel.startswith("input"):
                continue
            try:
                btn = page.locator(btn_sel).first
                if btn.count() > 0 and btn.is_visible():
                    with page.expect_file_chooser(timeout=5000) as fc_info:
                        btn.click()
                    file_chooser = fc_info.value
                    file_chooser.set_files(resolved_paths)
                    logger.debug(f"[CHATGPT_BROWSER] Attached file via file chooser: {btn_sel}")
                    uploaded = True
                    break
            except Exception as e:
                logger.debug(f"[CHATGPT_BROWSER] Attach button attempt failed ({btn_sel}): {e}")

    if not uploaded:
        return False

    # Synchronization: Wait for attachment upload progress to complete (up to 15s)
    upload_start = time.time()
    time.sleep(1.5)
    while time.time() - upload_start < 15.0:
        try:
            has_spinner = page.evaluate("""() => {
                const spinners = document.querySelectorAll('[role="progressbar"], div[class*="spinner"], div[class*="loading"], [data-testid*="upload-progress"]');
                for (const s of spinners) {
                    if (s.offsetWidth > 0 || s.offsetHeight > 0) return true;
                }
                return false;
            }""")
            if not has_spinner:
                break
        except Exception:
            pass
        time.sleep(0.5)

    return True


def _insert_prompt_and_submit(page: Any, prompt_text: str) -> bool:
    """Inserts prompt into the ChatGPT prompt composer and triggers submission."""
    target_input = None
    for sel in CHATGPT_PROMPT_INPUT_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                target_input = loc
                break
        except Exception:
            continue

    if not target_input:
        logger.error("[CHATGPT_BROWSER] Could not locate ChatGPT prompt composer.")
        return False

    try:
        target_input.click()
        target_input.fill(prompt_text)
        time.sleep(0.5)
    except Exception as exc:
        logger.warning(f"[CHATGPT_BROWSER] fill() failed ({exc}), attempting evaluate...")
        try:
            page.evaluate(
                """([sel, text]) => {
                    const el = document.querySelector(sel);
                    if (el) {
                        if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
                            el.value = text;
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                        } else {
                            el.innerText = text;
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                        }
                    }
                }""",
                [sel, prompt_text],
            )
            time.sleep(0.5)
        except Exception as eval_exc:
            logger.error(f"[CHATGPT_BROWSER] Failed to set prompt text: {eval_exc}")
            return False

    # Wait briefly for send button to become enabled
    btn_ready = False
    send_btn = None
    wait_btn_start = time.time()
    while time.time() - wait_btn_start < 5.0:
        for send_sel in CHATGPT_SEND_BUTTON_SELECTORS:
            try:
                b = page.locator(send_sel).first
                if b.count() > 0 and b.is_visible() and b.is_enabled():
                    send_btn = b
                    btn_ready = True
                    break
            except Exception:
                continue
        if btn_ready:
            break
        time.sleep(0.3)

    if send_btn:
        try:
            send_btn.click()
            logger.debug("[CHATGPT_BROWSER] Clicked enabled send button.")
            time.sleep(1.0)
            return True
        except Exception:
            pass

    # Fallback to Enter key
    try:
        target_input.press("Enter")
        logger.debug("[CHATGPT_BROWSER] Pressed Enter key to submit prompt.")
        time.sleep(1.0)
        return True
    except Exception as e:
        logger.error(f"[CHATGPT_BROWSER] Enter key submission failed: {e}")
        return False


def _get_existing_image_srcs(page: Any) -> set[str]:
    """Collects all image src attributes currently in the DOM before generation starts."""
    try:
        raw_list = page.evaluate(
            """() => Array.from(document.querySelectorAll('img'))
               .map(el => el.src || el.getAttribute('src') || '')
               .filter(Boolean)"""
        )
        return set(raw_list) if raw_list else set()
    except Exception:
        return set()


def _is_user_attachment_or_preexisting(
    page: Any,
    img_locator: Any,
    img_src: str,
    preexisting_srcs: Optional[set[str]] = None,
) -> bool:
    """
    Evaluates whether an image element belongs to a user turn, composer attachment,
    or existed prior to prompt submission.
    """
    if preexisting_srcs and img_src in preexisting_srcs:
        return True

    try:
        info = img_locator.evaluate(
            """(el) => {
                if (!el) return { is_user: true, is_assistant: false };
                const userTurn = el.closest("article[data-testid*='conversation-turn-user'], div[data-message-author-role='user'], div[data-testid*='attachment'], .attachment-preview, form, fieldset");
                if (userTurn) return { is_user: true, is_assistant: false };
                const assistantTurn = el.closest("article[data-testid*='conversation-turn-assistant'], div[data-message-author-role='assistant']");
                const alt = el.getAttribute('alt') || '';
                const src = el.getAttribute('src') || el.src || '';
                const isGenerated = Boolean(assistantTurn || alt.toLowerCase().includes('generated') || src.includes('dalle') || src.includes('oaidalle'));
                return { is_user: false, is_assistant: isGenerated };
            }"""
        )
        if info.get("is_user", False):
            return True
        if not info.get("is_assistant", False):
            return True
        return False
    except Exception as exc:
        logger.debug(f"[CHATGPT_BROWSER] Error evaluating user attachment status: {exc}")
        return True


def _validate_candidate_distinct_from_source(
    candidate_path: Path,
    source_thumbnail_path: Optional[Path],
    video_id: str,
) -> bool:
    """
    Validates that the extracted candidate image is not visually identical to the source thumbnail.
    Enforces SSIM < 0.985 safety check using existing thumbnail_image_guard infrastructure.
    """
    if not source_thumbnail_path or not source_thumbnail_path.exists() or not candidate_path.exists():
        return True

    try:
        from modules.thumbnail_image_guard import check_same_as_original
        is_same, metrics, reason = check_same_as_original(
            source_path=source_thumbnail_path,
            candidate_path=candidate_path,
            video_id=video_id,
            provider="chatgpt_fallback",
        )
        if is_same:
            logger.warning(
                f"[CHATGPT_BROWSER][SOURCE_EXCLUSION] Candidate image for {video_id} is identical to source thumbnail "
                f"(ssim={metrics.get('ssim', 1.0):.4f}, pixel_diff={metrics.get('pixel_diff_pct', 0.0):.2f}%): {reason}"
            )
            return False
        return True
    except Exception as exc:
        logger.warning(f"[CHATGPT_BROWSER] Source identity verification exception: {exc}")
        return True


def _wait_for_chatgpt_image(
    page: Any,
    video_id: str,
    output_image_path: Path,
    timeout_seconds: float,
    debug_dir: Path,
    source_thumbnail_path: Optional[Path] = None,
    preexisting_srcs: Optional[set[str]] = None,
) -> Tuple[bool, Optional[Path], str]:
    """Polls ChatGPT page for image generation completion, explicit refusal, or generation error."""
    start_time = time.perf_counter()
    poll_interval = 2.0

    while time.perf_counter() - start_time < timeout_seconds:
        elapsed = round(time.perf_counter() - start_time, 1)

        # Check for explicit policy refusal or generation errors in assistant response text
        try:
            text_content = page.evaluate(
                """() => {
                    const articles = document.querySelectorAll("article[data-testid*='conversation-turn-assistant'], article, div[data-message-author-role='assistant']");
                    if (articles.length > 0) {
                        return articles[articles.length - 1].innerText || '';
                    }
                    return document.body.innerText || '';
                }"""
            )
            if text_content:
                text_lower = text_content.lower()
                # 1. Policy Refusal Check
                for refusal_kw in CHATGPT_REFUSAL_KEYWORDS:
                    if refusal_kw in text_lower:
                        refusal_snippet = text_content[:200].replace("\n", " ").strip()
                        capture_chatgpt_debug_snapshot(page, video_id, "policy_refusal", debug_dir)
                        return False, None, f"GENERATION_REFUSED: ChatGPT policy refusal: '{refusal_snippet}'"

                # 2. Operational Error Check
                for error_kw in CHATGPT_ERROR_KEYWORDS:
                    if error_kw in text_lower:
                        error_snippet = text_content[:200].replace("\n", " ").strip()
                        capture_chatgpt_debug_snapshot(page, video_id, "generation_error", debug_dir)
                        return False, None, f"GENERATION_ERROR: ChatGPT generation error: '{error_snippet}'"
        except Exception as e:
            logger.debug(f"[CHATGPT_BROWSER] Text scan note: {e}")

        # Check for generated image elements
        for img_sel in CHATGPT_GENERATED_IMAGE_SELECTORS:
            try:
                imgs = page.locator(img_sel)
                count = imgs.count()
                if count > 0:
                    for idx in reversed(range(count)):
                        candidate_img = imgs.nth(idx)
                        if not candidate_img.is_visible():
                            continue

                        img_src = candidate_img.get_attribute("src") or ""
                        if not img_src:
                            continue

                        # Check for user attachment or pre-existing image
                        if _is_user_attachment_or_preexisting(page, candidate_img, img_src, preexisting_srcs):
                            logger.debug(f"[CHATGPT_BROWSER] Skipping user attachment / pre-existing image candidate: {img_src[:60]}")
                            continue

                        # Extract image to destination path
                        success = _extract_and_save_image(page, candidate_img, img_src, output_image_path)
                        if not success:
                            continue

                        # Validate candidate is not source-identical
                        if not _validate_candidate_distinct_from_source(output_image_path, source_thumbnail_path, video_id):
                            if output_image_path.exists():
                                try:
                                    output_image_path.unlink()
                                except Exception:
                                    pass
                            continue

                        logger.info(f"[CHATGPT_BROWSER] Successfully extracted and validated assistant-generated image for {video_id} ({output_image_path.stat().st_size} bytes)")
                        return True, output_image_path, "SUCCESS"
            except Exception as e:
                logger.debug(f"[CHATGPT_BROWSER] Image scan note ({img_sel}): {e}")

        time.sleep(poll_interval)

    capture_chatgpt_debug_snapshot(page, video_id, "timeout", debug_dir)
    return False, None, f"TIMEOUT: ChatGPT image generation timed out after {timeout_seconds}s"


def _extract_and_save_image(page: Any, img_locator: Any, img_src: str, output_path: Path) -> bool:
    """Extracts image bytes from img element (via direct download, canvas evaluation, or screenshot) and saves to file."""
    try:
        # If data URL, decode base64
        if img_src.startswith("data:image/"):
            header, base64_data = img_src.split(",", 1)
            raw_bytes = base64.b64decode(base64_data)
            output_path.write_bytes(raw_bytes)
        elif img_src.startswith("http") or img_src.startswith("blob:"):
            # Try canvas drawImage extraction for clean binary extraction
            base64_str = page.evaluate(
                """async (src) => {
                    return new Promise((resolve) => {
                        const img = new Image();
                        img.crossOrigin = 'anonymous';
                        img.onload = () => {
                            const canvas = document.createElement('canvas');
                            canvas.width = img.naturalWidth || img.width;
                            canvas.height = img.naturalHeight || img.height;
                            const ctx = canvas.getContext('2d');
                            ctx.drawImage(img, 0, 0);
                            resolve(canvas.toDataURL('image/png').split(',')[1]);
                        };
                        img.onerror = () => resolve(null);
                        img.src = src;
                    });
                }""",
                img_src,
            )
            if base64_str:
                raw_bytes = base64.b64decode(base64_str)
                output_path.write_bytes(raw_bytes)
            else:
                # Fallback to Playwright element screenshot
                img_locator.screenshot(path=str(output_path))
        else:
            img_locator.screenshot(path=str(output_path))

        # Validate with PIL
        if output_path.exists() and output_path.stat().st_size >= MIN_GENERATED_IMAGE_SIZE_BYTES:
            with Image.open(output_path) as img:
                img.verify()
            logger.debug(f"[CHATGPT_BROWSER] Successfully extracted and validated image ({output_path.stat().st_size} bytes)")
            return True
        return False
    except Exception as exc:
        logger.warning(f"[CHATGPT_BROWSER] Failed to extract image: {exc}")
        if output_path.exists():
            try:
                output_path.unlink()
            except Exception:
                pass
        return False
