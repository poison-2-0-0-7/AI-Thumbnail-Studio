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
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from loguru import logger
from playwright.sync_api import BrowserContext, Page, sync_playwright

from modules.config import MODULE0B_BROWSER_PROFILE_DIR, PROJECT_ROOT
from modules.module_0.email_find.youtube_business_email import find_system_chrome_executable
from modules.module_0.prospect_0b.injector import get_overlay_js, inject_selector_overlay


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


def launch_module0b_login_session() -> None:
    """
    Launch a normal, unautomated system Chrome session to log into YouTube manually.
    Saves session persistent state to data/browser_profiles/module_0b.
    Uses zero CDP automation flags so Google/YouTube sign-in succeeds 100% legitimately.
    """
    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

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
    print("1. A clean, unautomated Chrome window will open.")
    print("2. Click 'Sign in' and log into your YouTube/Google account.")
    print("3. Confirm your profile avatar appears on YouTube.")
    print("4. CLOSE THE CHROME WINDOW when finished to save your session.")
    print("5. Run `tai` again to start prospecting.")
    print("========================================\n")

    logger.info(f"[MODULE0B LOGIN] Executing unautomated Chrome login: {' '.join(cmd)}")
    proc = subprocess.Popen(cmd)
    proc.wait()

    print(f"\n[OK] Module 0B login session saved at: {profile_dir}\n")


def launch_module0b_prospecting_session(
    target_url: str = "https://www.youtube.com",
    intake_bridge: Optional[Any] = None,
    headless: bool = False,
    force_login: bool = False,
    fresh_session: bool = True,
) -> Dict[str, Any]:
    """
    Launch Module 0B dedicated persistent Chrome browser session for human YouTube prospecting.
    """
    profile_dir = MODULE0B_BROWSER_PROFILE_DIR.resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    if force_login or not is_module0b_authenticated(profile_dir):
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
    print("Logged-in YouTube session detected.")
    print("Starting fresh prospecting session...")
    print("========================================")

    if intake_bridge is not None:
        bridge = set_active_module0b_bridge(intake_bridge)
    else:
        bridge = get_active_module0b_bridge(launch_email_research=True)

    bridge.launch_email_research = True

    launch_args = [
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-infobars",
    ]
    ignore_flags = ["--no-sandbox", "--enable-automation"]

    debug_dir = PROJECT_ROOT / "data" / "debug" / "module0b"
    debug_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=headless,
                channel="chrome",
                args=launch_args,
                ignore_default_args=ignore_flags,
                viewport={"width": 1440, "height": 900},
            )
        except Exception as exc:
            logger.warning(f"[MODULE_0B][BROWSER] System Chrome launch failed ({exc}), falling back to Chromium...")
            ctx = p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                headless=headless,
                args=launch_args,
                ignore_default_args=ignore_flags,
                viewport={"width": 1440, "height": 900},
            )

        # Pre-inject JS into every page, tab, and frame automatically from moment zero
        js_content = get_overlay_js()
        if js_content:
            ctx.add_init_script(js_content)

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

        ctx.expose_binding("pySelectCandidate", _rpc_select)
        ctx.expose_binding("pyDeselectCandidate", _rpc_deselect)
        ctx.expose_binding("pyProcessBatch", _rpc_batch)
        ctx.expose_binding("pyGetSelectedCandidates", _rpc_get_selected)
        ctx.expose_binding("pyGetSelectedState", _rpc_get_state)
        ctx.expose_binding("pyClearSelections", _rpc_clear)

        # Helper to attach load, framenavigated, console, and pageerror handlers to any page in context
        def _attach_page_handlers(pg: Page):
            pg.on("console", lambda msg: logger.info(f"[MODULE0B][CONSOLE] {msg.type}: {msg.text}"))
            pg.on("pageerror", lambda err: logger.error(f"[MODULE0B][PAGEERROR] {err}"))

            def _on_load(p: Page):
                p_url = getattr(p, "url", "unknown")
                auth_cnt = len(getattr(bridge, "selected_candidates", []))
                ver_num = getattr(bridge, "selection_version", 0)
                logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=NAVIGATION_BRIDGE bridge_id={id(bridge)} selected_count={auth_cnt} version={ver_num} url={p_url}")

                def _do_inject(attempts_left=5):
                    try:
                        if p and not p.is_closed() and "youtube.com" in p.url.lower():
                            res = inject_selector_overlay(p, bridge)
                            if isinstance(res, dict) and res.get("error"):
                                raise RuntimeError(res["error"])
                    except Exception as exc:
                        if attempts_left > 0 and p and not p.is_closed():
                            time.sleep(0.2)
                            _do_inject(attempts_left - 1)

                _do_inject()

            pg.on("load", _on_load)
            pg.on("framenavigated", lambda f: _on_load(f.page) if f == pg.main_frame else None)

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
            target_page.goto(target_url, wait_until="domcontentloaded")

        ctx.on("page", lambda new_pg: _attach_page_handlers(new_pg))

        logger.info(f"[MODULE0B][DEBUG] TARGET PAGE CONFIRMED: YES | URL: {target_page.url}")

        # Inject selector overlay & log real DOM diagnostics
        inject_selector_overlay(target_page, bridge)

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
        summary: Dict[str, Any] = {}
        try:
            while len(ctx.pages) > 0:
                try:
                    for active_p in ctx.pages:
                        if active_p and not active_p.is_closed():
                            if "youtube.com" in active_p.url.lower():
                                active_p.evaluate("""() => {
                                    if (typeof window.__taiSyncStateFromPython === 'function' && !window.__taiHydrated) {
                                        window.__taiSyncStateFromPython();
                                    }
                                }""")
                except Exception:
                    pass
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n[MODULE_0B] Keyboard interrupt received. Finalizing selections...")
        except Exception as exc:
            logger.debug(f"[MODULE_0B][SESSION] Browser session ended: {exc}")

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
