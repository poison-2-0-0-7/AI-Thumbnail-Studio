"""
browser_session.py
==================
Playwright browser session launcher & lifecycle manager for Module 0B Human YouTube Prospecting.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from loguru import logger
from playwright.sync_api import BrowserContext, Page, sync_playwright

from modules.config import (
    MODULE0B_BROWSER_PROFILE_DIR,
    PROJECT_ROOT,
    patch_playwright_windows_driver_transport,
)
from modules.module_0.prospect_0b.injector import get_overlay_js, inject_selector_overlay
from modules.module_0.prospect_0b.diagnostic_logger import get_diagnostic_logger
from modules.window_management import (
    focus_and_restore_module0b_window,
    get_control_center_desktop_identity,
    get_control_center_hwnd_and_desktop,
    get_window_desktop_identity,
)


def is_module0b_authenticated(profile_dir: Optional[Path] = None) -> bool:
    """
    Check whether module_0b profile contains valid Google/YouTube OAuth login cookies.
    Inspects Default/Preferences JSON for account_info and falls back to Cookies DB file size.
    Does NOT depend on SQLite file locks, preventing WinError 32 false unauthenticated reports.
    """
    p = (profile_dir or MODULE0B_BROWSER_PROFILE_DIR).resolve()
    if not p.exists() or not p.is_dir():
        return False

    pref_file = p / "Default" / "Preferences"
    if pref_file.exists():
        try:
            data = json.loads(pref_file.read_text(encoding="utf-8", errors="ignore"))
            account_info = data.get("account_info", [])
            if isinstance(account_info, list) and len(account_info) > 0:
                acc = account_info[0]
                if isinstance(acc, dict) and (acc.get("email") or acc.get("gaia") or acc.get("account_id")):
                    logger.info(f"[MODULE_0B] Authenticated Google account detected in profile: {acc.get('email', 'authenticated')}")
                    return True
        except Exception as exc:
            logger.debug(f"[MODULE_0B] Preferences parse error: {exc}")

    # Fallback to Cookies file presence & size check (>1KB)
    cookies_db = p / "Default" / "Network" / "Cookies"
    if not cookies_db.exists():
        cookies_db = p / "Default" / "Cookies"

    if cookies_db.exists() and cookies_db.stat().st_size > 1024:
        return True

    return False


def is_youtube_page_authenticated(page: Page) -> bool:
    """
    Non-invasively inspect YouTube DOM for logged-in user avatar vs Sign In button.
    """
    try:
        avatar = page.locator("button#avatar-btn, yt-img-shadow#avatar-btn-image, ytd-topbar-menu-button-renderer #avatar-btn").first
        if avatar.is_visible(timeout=3000):
            return True
    except Exception:
        pass

    try:
        signin = page.locator("a[href*='accounts.google.com/ServiceLogin'], ytd-button-renderer:has-text('Sign in')").first
        if signin.is_visible(timeout=2000):
            return False
    except Exception:
        pass

    return is_module0b_authenticated(MODULE0B_BROWSER_PROFILE_DIR)


def build_login_subprocess_command(chrome_path: str, profile_dir: Path, target_url: str = "https://www.youtube.com") -> List[str]:
    """
    Construct pure system Chrome launch command for first-run manual login bootstrap.
    """
    return [
        chrome_path,
        f"--user-data-dir={profile_dir.resolve()}",
        "--no-first-run",
        "--no-default-browser-check",
        target_url,
    ]


def launch_module0b_login_session(target_desktop: Optional[int] = None) -> None:
    """
    Launch a normal, unautomated system Chrome session to log into YouTube manually.
    Saves session persistent state to data/browser_profiles/module_0b.
    Uses zero CDP automation flags so Google/YouTube sign-in succeeds 100% legitimately.
    """
    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    from modules.module_0b_google_login import find_system_chrome_executable
    chrome_path = find_system_chrome_executable()
    if not chrome_path:
        print("[!] Error: Could not locate system Google Chrome executable on this machine.")
        print("    Please install Google Chrome to perform initial YouTube login.")
        return

    cmd = build_login_subprocess_command(chrome_path, profile_dir)

    print("\n========================================")
    print("[MODULE0B LOGIN]")
    print(f"Chrome executable:\n  {chrome_path}\n")
    print(f"Profile:\n  {profile_dir}\n")
    print("Launch arguments:")
    print("  [")
    for arg in cmd[1:]:
        print(f"    {arg}")
    print("  ]")
    print("========================================")
    print("1. A clean, unautomated Chrome window is opening on your current interactive desktop.")
    print("2. Click 'Sign in' and log into your YouTube/Google account.")
    print("3. Confirm your profile avatar appears on YouTube.")
    print("4. CLOSE THE CHROME WINDOW when finished to save your session.")
    print("5. Run `tai` again to start prospecting.")
    print("========================================\n")

    logger.info(f"[MODULE0B LOGIN] Executing unautomated Chrome login: {' '.join(cmd)}")
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen(cmd, creationflags=creationflags)
    time.sleep(0.5)
    focus_and_restore_module0b_window(profile_dir)
    proc.wait()

    print(f"\n[OK] Module 0B login session saved at: {profile_dir}\n")


def launch_module0b_prospecting_session(
    target_url: str = "https://www.youtube.com",
    intake_bridge: Optional[Any] = None,
    headless: bool = False,
    force_login: bool = False,
    fresh_session: bool = True,
    target_desktop: Optional[int] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Launch Module 0B dedicated persistent Chrome browser session for human YouTube prospecting.
    """
    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    if session_id is None:
        session_id = os.getenv("TAI_MODULE0B_SESSION_ID") or f"M0B-{int(time.time())}"

    session_state_file = PROJECT_ROOT / "data" / "debug" / "module0b" / "session_state.json"
    session_state_file.parent.mkdir(parents=True, exist_ok=True)

    target_page: Optional[Page] = None
    browser_launched = False

    def _write_session_heartbeat(
        stage: str,
        youtube_ready: bool,
        interface_ready: bool = False,
        err: Optional[str] = None,
    ) -> None:
        try:
            from modules.module_0.prospect_0b.lifecycle_manager import find_chrome_pids_for_profile
            browser_pids = find_chrome_pids_for_profile(profile_dir) if browser_launched and youtube_ready else []
            t_title = ""
            t_url = ""
            if target_page:
                try:
                    t_url = getattr(target_page, "url", "") or ""
                    t_title = target_page.title() if hasattr(target_page, "title") else ""
                except Exception:
                    pass
            data = {
                "session_id": session_id,
                "pid": os.getpid(),
                "browser_pids": browser_pids,
                "stage": stage,
                "youtube_ready": youtube_ready,
                "interface_ready": interface_ready,
                "url": t_url,
                "title": t_title,
                "error": err,
                "updated_at": time.time(),
            }
            tmp_p = session_state_file.with_suffix(f".tmp.{os.getpid()}")
            tmp_p.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp_p.replace(session_state_file)
        except Exception as _hb_err:
            logger.debug(f"[MODULE0B][HEARTBEAT] write note: {_hb_err}")

    _write_session_heartbeat("STARTING", False, False)

    if force_login or not is_module0b_authenticated(profile_dir):
        _write_session_heartbeat("FAILED", False, False, err="Authentication required")
        launch_module0b_login_session()
        return {"status": "login_required", "processed": 0, "exported": 0}

    from modules.module_0.prospect_0b.intake_bridge import (
        Module0BIntakeBridge,
        get_active_module0b_bridge,
        set_active_module0b_bridge,
        reset_tai_session_state,
    )

    if fresh_session and intake_bridge is None:
        logger.info("[MODULE_0B] Initializing FRESH TAI prospecting session...")
        reset_tai_session_state()

    print("\n========================================")
    print("MODULE 0B — YOUTUBE PROSPECTING")
    print("========================================")
    print(f"Browser Profile: {profile_dir}")
    print("Workspace: Normal interactive Windows desktop")
    print(f"Session ID: {session_id}")
    print("Logged-in YouTube session detected.")
    print("Starting fresh prospecting session...")
    print("========================================")

    if intake_bridge is not None:
        bridge = set_active_module0b_bridge(intake_bridge)
    else:
        bridge = get_active_module0b_bridge(launch_email_research=False)

    bridge.launch_email_research = False
    from modules.module_0b_close_guarantee import (
        cleanup_stale_module0b_locks,
        cleanup_stale_module0b_processes,
    )
    cleanup_stale_module0b_processes(profile_dir, protected_pids={os.getpid()})
    cleanup_stale_module0b_locks(profile_dir)

    launch_args = [
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-infobars",
        "--disable-blink-features=AutomationControlled",
        "--disable-session-crashed-bubble",
        "--hide-crash-restore-bubble",
        "--disable-features=InfiniteSessionRestore",
        "--window-size=1440,900",
    ]

    debug_dir = PROJECT_ROOT / "data" / "debug" / "module0b"
    debug_dir.mkdir(parents=True, exist_ok=True)

    patch_playwright_windows_driver_transport()
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=headless,
                channel="chrome",
                args=launch_args,
                chromium_sandbox=True,
                viewport={"width": 1440, "height": 900},
            )
        except Exception as exc:
            logger.warning(f"[MODULE_0B][BROWSER] First launch attempt failed ({exc}). Cleaning stale locks and retrying...")
            cleanup_stale_module0b_processes(profile_dir)
            cleanup_stale_module0b_locks(profile_dir)
            time.sleep(0.5)
            try:
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=headless,
                    channel="chrome",
                    args=launch_args,
                    chromium_sandbox=True,
                    viewport={"width": 1440, "height": 900},
                )
            except Exception as exc2:
                logger.warning(f"[MODULE_0B][BROWSER] System Chrome retry failed ({exc2}), falling back to Chromium...")
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=headless,
                    args=launch_args,
                    chromium_sandbox=True,
                    viewport={"width": 1440, "height": 900},
                )

        browser_launched = True
        _write_session_heartbeat("WINDOW_DISCOVERY", False, False)

        # Pre-inject JS into every page, tab, and frame automatically from moment zero
        js_content = get_overlay_js()
        if js_content:
            try:
                ctx.add_init_script(js_content)
            except Exception as exc:
                logger.debug(f"[MODULE_0B][BROWSER] add_init_script note: {exc}")

        # Register RPC bindings on Playwright context
        def _rpc_select(source, payload):
            return bridge.handle_select_candidate(payload)

        def _rpc_deselect(source, payload):
            return bridge.handle_deselect_candidate(payload)

        def _rpc_batch(source, candidates_payload=None):
            return bridge.process_selected_batch(candidates_payload)

        def _rpc_get_selected(source):
            return bridge.get_state_payload()

        def _rpc_get_state(source):
            return bridge.get_state_payload()

        def _rpc_clear(source):
            return bridge.clear_selected_candidates()

        try:
            ctx.expose_binding("pySelectCandidate", _rpc_select)
            ctx.expose_binding("pyDeselectCandidate", _rpc_deselect)
            ctx.expose_binding("pyProcessBatch", _rpc_batch)
            ctx.expose_binding("pyGetSelectedCandidates", _rpc_get_selected)
            ctx.expose_binding("pyGetSelectedState", _rpc_get_state)
            ctx.expose_binding("pyClearSelections", _rpc_clear)
        except Exception as exc:
            logger.debug(f"[MODULE0B] Context expose_binding note (browser closed during setup): {exc}")
            return {}

        attached_pages = set()

        # Helper to attach console and pageerror handlers to any page in context
        def _attach_page_handlers(pg: Page):
            if pg in attached_pages:
                return
            attached_pages.add(pg)
            pg.on("console", lambda msg: logger.debug(f"[MODULE0B][CONSOLE] {msg.type}: {msg.text}"))
            pg.on("pageerror", lambda err: logger.debug(f"[MODULE0B][PAGEERROR] {err}"))

        pages = ctx.pages
        logger.info(f"[MODULE0B][DEBUG] Context count: 1")
        logger.info(f"[MODULE0B][DEBUG] Page count: {len(pages)}")

        target_page: Optional[Page] = None

        for idx, pg in enumerate(pages):
            pg_url = pg.url
            pg_title = pg.title()
            logger.info(f"[MODULE0B][DEBUG] PAGE {idx} | URL: {pg_url} | Title: {pg_title}")
            _attach_page_handlers(pg)
            if "youtube.com" in pg_url.lower():
                target_page = pg

        if not target_page:
            target_page = pages[0] if pages else ctx.new_page()
            _attach_page_handlers(target_page)
        
        curr_url = (getattr(target_page, "url", "") or "").lower()
        if "youtube.com" not in curr_url:
            _write_session_heartbeat("PAGE_LOADING", False, False)
            try:
                target_page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            except Exception as goto_err:
                logger.warning(f"[MODULE0B][BROWSER] page.goto notice (handling redirect/abort gracefully): {goto_err}")
            try:
                target_page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception as wait_err:
                logger.debug(f"[MODULE0B][BROWSER] wait_for_load_state note: {wait_err}")

        # Attach close / crash listeners
        ctx.on("close", lambda: logger.warning("[MODULE0B] PLAYWRIGHT CONTEXT 'close' EVENT FIRED!"))

        ctx.on("page", lambda new_pg: _attach_page_handlers(new_pg))

        logger.info(f"[MODULE0B][DEBUG] TARGET PAGE CONFIRMED: YES | URL: {target_page.url}")

        target_closed_event = threading.Event()
        def _on_target_close():
            logger.warning(f"[MODULE0B] TARGET PAGE 'close' EVENT FIRED! URL={getattr(target_page, 'url', 'unknown')}")
            target_closed_event.set()
        def _on_target_crash():
            logger.error(f"[MODULE0B] TARGET PAGE 'crash' EVENT FIRED! URL={getattr(target_page, 'url', 'unknown')}")
            target_closed_event.set()
        target_page.on("close", lambda: _on_target_close())
        target_page.on("crash", lambda: _on_target_crash())

        # Inject selector overlay & verify real DOM diagnostics
        inj_diag = inject_selector_overlay(target_page, bridge)
        interface_ready = bool(
            inj_diag.get("overlay_root_attached")
            or inj_diag.get("widget_exists")
            or inj_diag.get("widget_visible")
            or inj_diag.get("cards_found", 0) > 0
        )
        yt_ready = bool("youtube.com" in (getattr(target_page, "url", "") or "").lower())

        if not (yt_ready and interface_ready):
            retry_start = time.time()
            while time.time() - retry_start < 5.0 and not (yt_ready and interface_ready):
                time.sleep(0.5)
                yt_ready = bool("youtube.com" in (getattr(target_page, "url", "") or "").lower())
                inj_diag = inject_selector_overlay(target_page, bridge)
                interface_ready = bool(
                    inj_diag.get("overlay_root_attached")
                    or inj_diag.get("widget_exists")
                    or inj_diag.get("widget_visible")
                    or inj_diag.get("cards_found", 0) > 0
                )

        final_stage = "ACTIVE" if (yt_ready and interface_ready) else "PAGE_LOADING"
        _write_session_heartbeat(final_stage, youtube_ready=yt_ready, interface_ready=interface_ready)
        if not headless and os.getenv("TAI_MODULE0B_MANAGED_WINDOW") != "1":
            focus_and_restore_module0b_window(profile_dir, target_desktop=target_desktop)

        # Debug screenshots only taken if MODULE0B_DEBUG_SCREENSHOTS=1
        if os.getenv("MODULE0B_DEBUG_SCREENSHOTS") == "1":
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            before_path = debug_dir / f"module0b_before_{ts}.png"
            before_std = debug_dir / "module0b_before.png"
            try:
                target_page.screenshot(path=str(before_path))
                target_page.screenshot(path=str(before_std))
                logger.info(f"[MODULE0B][SCREENSHOT] BEFORE injection screenshot: {before_path}")
            except Exception as exc:
                logger.warning(f"[MODULE0B][SCREENSHOT] Before screenshot error: {exc}")

            after_path = debug_dir / f"module0b_after_{ts}.png"
            after_std = debug_dir / "module0b_after.png"
            try:
                target_page.screenshot(path=str(after_path))
                target_page.screenshot(path=str(after_std))
                logger.info(f"[MODULE0B][SCREENSHOT] AFTER injection screenshot: {after_path}")
            except Exception as exc:
                logger.warning(f"[MODULE0B][SCREENSHOT] After screenshot error: {exc}")

            time.sleep(3.0)
            after_3s_path = debug_dir / f"module0b_after_3s_{ts}.png"
            try:
                target_page.screenshot(path=str(after_3s_path))
                logger.info(f"[MODULE0B][SCREENSHOT] AFTER 3S screenshot: {after_3s_path}")
            except Exception as exc:
                logger.warning(f"[MODULE0B][SCREENSHOT] After 3s screenshot error: {exc}")

        # Main interaction loop: Wait while browser is open or until Ctrl+C
        from modules.module_0b_close_guarantee import is_module0b_browser_process_running

        missing_process_count = 0
        missing_window_count = 0
        loop_tick = 0
        summary: Dict[str, Any] = {}
        try:
            while True:
                loop_tick += 1
                # 0. Check if target page closed event fired
                if target_closed_event.is_set():
                    yt_remaining = [p for p in ctx.pages if not p.is_closed() and "youtube.com" in (getattr(p, "url", "") or "").lower()]
                    if not yt_remaining:
                        print(f"[MODULE_0B] Exit loop (tick {loop_tick}): Target YouTube page was closed by user.")
                        logger.info(f"[MODULE_0B] Target YouTube page closed by user at tick {loop_tick}.")
                        break
                    else:
                        target_page = yt_remaining[0]
                        target_closed_event.clear()

                # 1. Check if context is closed
                if ctx.is_closed():
                    print(f"[MODULE_0B] Exit loop (tick {loop_tick}): Browser context closed.")
                    logger.info(f"[MODULE_0B] Browser context closed at tick {loop_tick}.")
                    break

                # 2. Query pages safely
                try:
                    pages = ctx.pages
                    if not pages or len(pages) == 0:
                        print(f"[MODULE_0B] Exit loop (tick {loop_tick}): All browser pages closed (empty pages list).")
                        logger.info(f"[MODULE_0B] All browser pages closed at tick {loop_tick}.")
                        break
                except Exception as p_exc:
                    print(f"[MODULE_0B] Exit loop (tick {loop_tick}): Browser context unreachable: {p_exc}")
                    logger.info(f"[MODULE_0B] Browser context unreachable at tick {loop_tick}: {p_exc}")
                    break

                # 3. Check if any browser process is alive (debounced across multiple checks)
                if not is_module0b_browser_process_running(profile_dir=profile_dir):
                    missing_process_count += 1
                    if missing_process_count >= 3:
                        print(f"[MODULE_0B] Exit loop (tick {loop_tick}): Browser process no longer running (confirmed after 3 checks).")
                        logger.info(f"[MODULE_0B] Browser process no longer running at tick {loop_tick}.")
                        break
                else:
                    missing_process_count = 0

                # 3b. On Win32, verify the top-level OS browser window is still present
                if sys.platform == "win32":
                    try:
                        from modules.module_0.prospect_0b.lifecycle_manager import find_browser_window_authoritative
                        win_check = find_browser_window_authoritative(profile_dir=profile_dir)
                        if not win_check:
                            missing_window_count += 1
                            if missing_window_count >= 5:
                                print(f"[MODULE_0B] Exit loop (tick {loop_tick}): Browser window was closed by user.")
                                logger.info(f"[MODULE_0B] Browser window was closed by user at tick {loop_tick}.")
                                break
                        else:
                            missing_window_count = 0
                    except Exception:
                        pass

                # 4. Sync state with active YouTube pages
                alive_pages = [p for p in pages if not p.is_closed()]
                if not alive_pages:
                    print(f"[MODULE_0B] Exit loop (tick {loop_tick}): All browser pages closed (no alive pages).")
                    logger.info(f"[MODULE_0B] All browser pages closed at tick {loop_tick}.")
                    break

                for active_p in alive_pages:
                    try:
                        if not active_p.is_closed() and "youtube.com" in active_p.url.lower():
                            active_p.evaluate("""() => {
                                if (typeof window.__taiSyncStateFromPython === 'function' && !window.__taiHydrated) {
                                    window.__taiSyncStateFromPython();
                                }
                            }""")
                    except Exception:
                        pass

                _write_session_heartbeat("ACTIVE", True)
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n[MODULE_0B] Keyboard interrupt received. Finalizing selections...")
            _write_session_heartbeat("STOPPED", False)
        except Exception as exc:
            logger.debug(f"[MODULE_0B][SESSION] Browser session ended: {exc}")
            _write_session_heartbeat("FAILED", False, err=str(exc))

        _write_session_heartbeat("STOPPED", False)

        # Notify Control Center server immediately that Module 0B has closed so pending selections finalize at once
        try:
            import urllib.request
            req = urllib.request.Request(
                "http://127.0.0.1:8765/api/module0b/close",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.5):
                logger.info("[MODULE0B] Successfully notified Control Center server of session close.")
        except Exception as notify_exc:
            logger.debug(f"[MODULE0B] Server close notification note (server may be offline): {notify_exc}")

        # Flush any remaining un-processed selections on close
        if bridge.selected_candidates:
            print(f"\n[MODULE_0B] Flushing {len(bridge.selected_candidates)} remaining selected candidates...")
            summary = bridge.process_selected_batch()

        try:
            ctx.close()
        except Exception:
            pass

    print("\n========================================")
    print("MODULE 0B SESSION SUMMARY")
    print("========================================")
    print(f"Total Selected:             {summary.get('total_selected', 0)}")
    print(f"Already Known / Duplicate:  {summary.get('already_known', 0)}")
    print(f"Newly Exported to CSV:      {summary.get('newly_exported', 0)}")
    print(f"Rejected (No Email):        {summary.get('rejected_no_email', 0)}")
    print(f"Downstream Attempted:       {summary.get('downstream_attempted', 0)}")
    print(f"Downstream Succeeded:       {summary.get('downstream_succeeded', 0)}")
    print(f"Downstream Failed:          {summary.get('downstream_failed', 0)}")
    print(f"Titan Mail Drafts Created:  {summary.get('titan_drafts_created', 0)}")
    print("========================================\n")

    return summary
