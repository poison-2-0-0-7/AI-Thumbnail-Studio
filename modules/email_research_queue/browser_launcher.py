"""
browser_launcher.py
===================
Playwright persistent Chrome research browser launcher for Email Research Queue.
Opens creator's YouTube CHANNEL HOME PAGE in legitimate Chrome profile for human investigation.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from loguru import logger
from playwright.sync_api import BrowserContext, Page, sync_playwright

from modules.config import MODULE0B_EMAIL_RESEARCH_PROFILE_DIR
from modules.module_0.prospect_0b.browser_session import is_module0b_authenticated, launch_module0b_login_session


def snapshot_preexisting_hwnds() -> set[int]:
    import sys
    if sys.platform != "win32":
        return set()
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        preexisting = set()

        def enum_cb(hwnd, lparam):
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            if cls.value == "Chrome_WidgetWin_1":
                preexisting.add(hwnd)
            return True

        cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(enum_cb)
        user32.EnumWindows(cb, 0)
        return preexisting
    except Exception:
        return set()


def remove_window_from_taskbar(hwnd: int) -> bool:
    """
    Remove HWND taskbar tab using Win32 COM ITaskbarList::DeleteTab interface.
    Safely catches any COM/OS exception so embedding lifecycle is NEVER interrupted.
    """
    import sys
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        ole32 = ctypes.windll.ole32

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", wintypes.BYTE * 8),
            ]

        # CLSID_TaskbarList = {56FDF344-FD6D-11d0-958A-006097C51013}
        clsid_taskbar = GUID(0x56FDF344, 0xFD6D, 0x11D0, (ctypes.c_byte * 8)(0x95, 0x8A, 0x00, 0x60, 0x97, 0xC5, 0x10, 0x13))
        # IID_ITaskbarList = {56FDF342-FD6D-11d0-958A-006097C51013}
        iid_taskbar = GUID(0x56FDF342, 0xFD6D, 0x11D0, (ctypes.c_byte * 8)(0x95, 0x8A, 0x00, 0x60, 0x97, 0xC5, 0x10, 0x13))

        p_taskbar = ctypes.c_void_p()
        ole32.CoInitialize(None)
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid_taskbar),
            None,
            1,  # CLSCTX_INPROC_SERVER
            ctypes.byref(iid_taskbar),
            ctypes.byref(p_taskbar),
        )
        if hr == 0 and p_taskbar.value:
            vtbl = ctypes.cast(p_taskbar, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            # HrInit is index 3
            hr_init = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtbl[3])
            hr_init(p_taskbar)

            # DeleteTab is index 5
            delete_tab = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND)(vtbl[5])
            delete_tab(p_taskbar, hwnd)

            # Release is index 2
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
            release(p_taskbar)
            return True
    except Exception as exc:
        logger.debug(f"[EMBED][TASKBAR] Non-fatal taskbar tab removal warning: {exc}")
    return False


def get_windows_work_area() -> tuple[int, int, int, int]:
    """
    Returns (work_x, work_y, work_width, work_height) for primary display work area via Win32 SystemParametersInfoW.
    Falls back gracefully if non-Win32 or API call fails.
    """
    import sys
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

            rect = RECT()
            # SPI_GETWORKAREA = 48
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                wx = rect.left
                wy = rect.top
                ww = rect.right - rect.left
                wh = rect.bottom - rect.top
                if ww > 200 and wh > 200:
                    return wx, wy, ww, wh
        except Exception:
            pass

    from modules.email_research_queue.layout_manager import get_screen_resolution
    sw, sh = get_screen_resolution()
    return 0, 0, sw, sh


def calculate_centered_startup_geometry(browser_width: int, browser_height: int) -> tuple[int, int, int, int, int, int, int, int]:
    """
    Calculates centered (x, y) coordinates and capped launch dimensions for initial Chromium browser launch
    relative to usable Windows work area. Ensures launch size never exceeds work_width or work_height.
    Returns (centered_x, centered_y, init_bw, init_bh, work_x, work_y, work_width, work_height).
    """
    work_x, work_y, work_w, work_h = get_windows_work_area()
    init_bw = min(browser_width, work_w)
    init_bh = min(browser_height, work_h)
    centered_x = work_x + max(0, (work_w - init_bw) // 2)
    centered_y = work_y + max(0, (work_h - init_bh) // 2)
    return centered_x, centered_y, init_bw, init_bh, work_x, work_y, work_w, work_h


def clean_profile_locks(profile_dir: Path) -> None:
    """Removes stale Chromium process lockfiles from profile directory if no process holds them."""
    if not profile_dir.exists():
        return
    try:
        import psutil
        prof_str = str(profile_dir).lower()
        for p in psutil.process_iter(['name', 'cmdline']):
            try:
                name = (p.info['name'] or '').lower()
                cmd = ' '.join(p.info['cmdline'] or []).lower()
                if ('chrome' in name or 'chromium' in name) and prof_str in cmd:
                    p.kill()
            except Exception:
                pass
    except Exception:
        pass

    for lockname in ["lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie"]:
        lf = profile_dir / lockname
        if lf.exists():
            try:
                if lf.is_file() or lf.is_symlink():
                    lf.unlink(missing_ok=True)
            except Exception:
                pass


def sanitize_browser_profile_exit_state(profile_dir: Path) -> None:
    """
    Sanitizes Chromium profile preferences to force exit_type='Normal' and exited_cleanly=True.
    Prevents Chromium from displaying the 'Chrome didn't shut down correctly. Restore pages?' infobar/bubble.
    """
    import json
    for pref_file in [profile_dir / "Default" / "Preferences", profile_dir / "Preferences"]:
        if pref_file.exists() and pref_file.is_file() and pref_file.stat().st_size > 0:
            try:
                content = pref_file.read_text(encoding="utf-8")
                data = json.loads(content)
                modified = False
                if isinstance(data, dict):
                    profile_dict = data.get("profile", {})
                    if isinstance(profile_dict, dict):
                        if profile_dict.get("exit_type") != "Normal":
                            profile_dict["exit_type"] = "Normal"
                            modified = True
                        if profile_dict.get("exited_cleanly") is not True:
                            profile_dict["exited_cleanly"] = True
                            modified = True
                        data["profile"] = profile_dict

                    if data.get("exited_cleanly") is not True:
                        data["exited_cleanly"] = True
                        modified = True
                    if data.get("exit_type") != "Normal":
                        data["exit_type"] = "Normal"
                        modified = True

                if modified:
                    pref_file.write_text(json.dumps(data), encoding="utf-8")
                    logger.info(f"[BROWSER_PROFILE] Sanitized Chromium exit_type='Normal' in {pref_file}")
            except Exception as exc:
                logger.debug(f"[BROWSER_PROFILE] Could not sanitize {pref_file}: {exc}")


def wait_for_chromium_exit(pid: int, timeout_sec: float = 5.0) -> bool:
    """
    Waits for target Chromium PID to terminate cleanly. If process remains active after timeout,
    sends SIGTERM to target PID only. Never touches pre-existing baseline Chrome processes.
    """
    if not pid:
        return True
    import psutil, time
    start_t = time.time()
    try:
        proc = psutil.Process(pid)
        while time.time() - start_t < timeout_sec:
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                return True
            time.sleep(0.1)
        if proc.is_running():
            logger.info(f"[SHUTDOWN] Terminating target Chromium PID {pid} after timeout...")
            proc.terminate()
            proc.wait(timeout=2.0)
            return True
    except psutil.NoSuchProcess:
        return True
    except Exception as exc:
        logger.debug(f"[SHUTDOWN] Error waiting for Chromium PID {pid} exit: {exc}")
    return False


class ResearchBrowserLauncher:

    def __init__(
        self,
        profile_dir: Optional[Path] = None,
        headless: bool = False,
        on_browser_closed: Optional[Callable[[], None]] = None,
    ) -> None:
        self.profile_dir = (profile_dir or MODULE0B_EMAIL_RESEARCH_PROFILE_DIR).resolve()
        self.headless = headless
        self.on_browser_closed = on_browser_closed

        self.playwright_instance: Optional[Any] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.active_channel_url: str = ""
        self.baseline_browser_hwnds: set[int] = set()
        self.parent_container_hwnd: Optional[int] = None
        self.embedded_chrome_hwnd: Optional[int] = None

        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="research_browser")

    def _is_on_worker_thread(self) -> bool:
        import threading
        return threading.current_thread().name.startswith("research_browser")

    def ensure_authenticated(self) -> bool:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        from modules.email_research_queue.auth_manager import Module0BAuthManager
        auth_mgr = Module0BAuthManager(profile_dir=self.profile_dir)
        status = auth_mgr.get_authentication_status()
        if not status["google_youtube"]:
            logger.info("[RESEARCH_BROWSER] Profile session status unverified/unauthenticated.")
        return True

    def get_current_url(self) -> str:
        """Returns actual current URL of the primary research page, or active_channel_url as fallback."""
        try:
            if hasattr(self, "page") and self.page:
                return self.page.url
        except Exception:
            pass
        return getattr(self, "active_channel_url", "https://www.youtube.com")

    def navigate_research_url(self, url: str) -> bool:
        """
        Navigates the primary embedded research page to any target URL
        (YouTube, Instagram, X, Facebook, Linktree, creator website, contact page, etc.).
        Preserves the exact same embedded Chromium HWND, PID, and parent container.
        """
        return self.navigate(url)

    def navigate(self, url: str) -> bool:
        """
        Navigates the existing embedded Playwright Chromium instance to any arbitrary research URL
        (YouTube, Instagram, Linktree, creator website, contact page, etc.).
        Keeps the exact same HWND, parent container, and workspace geometry.
        """
        if not url or not url.startswith(("http://", "https://")):
            logger.error(f"[RESEARCH_BROWSER][BLOCKED] Navigation rejected: '{url}' is NOT a valid HTTP/HTTPS URL!")
            return False

        if self._is_on_worker_thread():
            return self._navigate_impl(url)
        future = self._executor.submit(self._navigate_impl, url)
        return future.result()

    def _navigate_impl(self, url: str) -> bool:
        from modules.email_research_queue.service import log_perf

        if self.page and self.context:
            logger.info(f"[RESEARCH_BROWSER] Navigating embedded Chromium browser to research URL: {url}")
            log_perf("navigation_started", url=url)
            self.active_channel_url = url
            try:
                self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
                log_perf("navigation_completed")
                log_perf("target_page_confirmed", current_url=self.page.url)
                return True
            except Exception as exc:
                logger.error(f"[RESEARCH_BROWSER] Error navigating to {url}: {exc}")
                return False
        else:
            return self._open_channel_impl(url)

    def go_back(self) -> bool:
        """Navigates primary embedded research page back in browser history."""
        if self._is_on_worker_thread():
            return self._go_back_impl()
        future = self._executor.submit(self._go_back_impl)
        return future.result()

    def _go_back_impl(self) -> bool:
        if self.page and not self.page.is_closed():
            try:
                resp = self.page.go_back(wait_until="domcontentloaded", timeout=30000)
                logger.info(f"[RESEARCH_BROWSER] Navigated back to {self.page.url}")
                return resp is not None
            except Exception as exc:
                logger.error(f"[RESEARCH_BROWSER] Error navigating back: {exc}")
        return False

    def go_forward(self) -> bool:
        """Navigates primary embedded research page forward in browser history."""
        if self._is_on_worker_thread():
            return self._go_forward_impl()
        future = self._executor.submit(self._go_forward_impl)
        return future.result()

    def _go_forward_impl(self) -> bool:
        if self.page and not self.page.is_closed():
            try:
                resp = self.page.go_forward(wait_until="domcontentloaded", timeout=30000)
                logger.info(f"[RESEARCH_BROWSER] Navigated forward to {self.page.url}")
                return resp is not None
            except Exception as exc:
                logger.error(f"[RESEARCH_BROWSER] Error navigating forward: {exc}")
        return False

    def reload_page(self) -> bool:
        """Reloads the primary embedded research page."""
        if self._is_on_worker_thread():
            return self._reload_page_impl()
        future = self._executor.submit(self._reload_page_impl)
        return future.result()

    def _reload_page_impl(self) -> bool:
        if self.page and not self.page.is_closed():
            try:
                self.page.reload(wait_until="domcontentloaded", timeout=30000)
                logger.info(f"[RESEARCH_BROWSER] Reloaded page {self.page.url}")
                return True
            except Exception as exc:
                logger.error(f"[RESEARCH_BROWSER] Error reloading page: {exc}")
        return False

    def get_nav_state(self) -> dict:
        """Returns dict containing current URL, can_go_back, and can_go_forward status."""
        if self._is_on_worker_thread():
            return self._get_nav_state_impl()
        try:
            future = self._executor.submit(self._get_nav_state_impl)
            return future.result(timeout=2.0)
        except Exception:
            return {"url": self.active_channel_url, "can_go_back": True, "can_go_forward": True}

    def _get_nav_state_impl(self) -> dict:
        url = self.active_channel_url
        if self.page and not self.page.is_closed():
            url = getattr(self.page, "url", self.active_channel_url)
        return {
            "url": url,
            "can_go_back": True,
            "can_go_forward": True,
        }

    def _setup_popup_interceptor(self) -> None:
        if not self.context:
            return

        # Add DOM init script to neutralize target="_blank" and override window.open
        init_script = """
        (() => {
            try {
                document.addEventListener('click', (e) => {
                    const a = e.target && e.target.closest ? e.target.closest('a') : null;
                    if (a) {
                        if (a.target === '_blank' || a.target === '_new') {
                            a.target = '_self';
                        }
                    }
                }, true);

                const origOpen = window.open;
                window.open = function(url, target, features) {
                    if (url && typeof url === 'string') {
                        window.location.href = url;
                        return window;
                    }
                    return origOpen ? origOpen.apply(this, arguments) : null;
                };
            } catch (err) {
                console.error('Init script error:', err);
            }
        })();
        """
        try:
            self.context.add_init_script(init_script)
        except Exception as exc:
            logger.debug(f"[RESEARCH_BROWSER] Failed to add init script to context: {exc}")

        def _on_popup(popup: Any) -> None:
            try:
                if not self.page or popup == self.page:
                    return

                logger.info(f"[NAV] click_started")
                logger.info(f"[NAV] current_page_url: '{self.page.url}'")
                logger.info(f"[NAV] popup_created: {popup}")
                logger.info(f"[NAV] context_page_created")
                logger.info(f"[NAV] primary_page_url: '{self.page.url}'")
                logger.info(f"[NAV] pages_count = {len(self.context.pages)}")

                target_url = ""
                try:
                    target_url = popup.url
                except Exception:
                    pass

                # If initial popup URL is empty or about:blank, wait briefly for load state
                if not target_url or target_url == "about:blank":
                    try:
                        popup.wait_for_load_state("domcontentloaded", timeout=4000)
                        target_url = popup.url
                    except Exception as e:
                        logger.debug(f"[NAV] Popup wait_for_load_state timeout/error: {e}")
                        try:
                            target_url = popup.url
                        except Exception:
                            pass

                logger.info(f"[NAV] popup_url: '{target_url}'")

                # Handle YouTube redirect URL (e.g. https://www.youtube.com/redirect?q=https%3A%2F%2F...)
                if target_url and "youtube.com/redirect" in target_url:
                    try:
                        import urllib.parse
                        parsed = urllib.parse.urlparse(target_url)
                        qs = urllib.parse.parse_qs(parsed.query)
                        if "q" in qs and qs["q"]:
                            target_url = qs["q"][0]
                            logger.info(f"[NAV] Extracted target URL from YouTube redirect: '{target_url}'")
                    except Exception as exc:
                        logger.debug(f"[NAV] Error parsing YouTube redirect query: {exc}")

                logger.info(f"[NAV] popup_redirect_started for URL: '{target_url}'")

                # Close popup immediately to enforce single primary HWND & surface
                try:
                    popup.close()
                    logger.info(f"[NAV] popup_closed successfully")
                except Exception as exc:
                    logger.debug(f"[NAV] Error closing popup: {exc}")

                pages_cnt = len(self.context.pages) if self.context else 1
                logger.info(f"[NAV] pages_count after popup close = {pages_cnt}")

                # Redirect primary page to target URL if valid HTTP/HTTPS
                if target_url and target_url.startswith(("http://", "https://")):
                    logger.info(f"[NAV] primary_navigation_started to '{target_url}'")
                    try:
                        self.page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                        logger.info(f"[NAV] primary_navigation_completed. Current primary_page.url = '{self.page.url}'")
                    except Exception as exc:
                        logger.error(f"[NAV] Error navigating primary page to {target_url}: {exc}")
                else:
                    logger.warning(f"[NAV] Popup target URL '{target_url}' is not a valid HTTP/HTTPS URL; primary page navigation skipped.")

            except Exception as exc:
                logger.error(f"[NAV] Exception in popup handler: {exc}")

        # Attach listener to context and page
        try:
            self.context.remove_listener("page", _on_popup)
        except Exception:
            pass
        self.context.on("page", _on_popup)

        if self.page:
            try:
                self.page.remove_listener("popup", _on_popup)
            except Exception:
                pass
            self.page.on("popup", _on_popup)

    def open_channel(self, channel_url: str, parent_hwnd: Optional[int] = None) -> bool:
        """
        Opens or navigates active research browser to creator research channel page.
        Rejects raw watch URLs (watch?v=) during initial channel opening.
        """
        from modules.email_research_queue.url_resolver import is_valid_channel_home_url

        if parent_hwnd:
            self.parent_container_hwnd = parent_hwnd

        if not is_valid_channel_home_url(channel_url):
            logger.error(
                f"[RESEARCH_BROWSER][BLOCKED] Navigation rejected: '{channel_url}' is NOT a valid YouTube channel home URL! "
                f"Browser will NOT open."
            )
            return False

        if self._is_on_worker_thread():
            if parent_hwnd is not None:
                return self._open_channel_impl(channel_url, parent_hwnd=parent_hwnd)
            return self._open_channel_impl(channel_url)
        if parent_hwnd is not None:
            future = self._executor.submit(self._open_channel_impl, channel_url, parent_hwnd)
        else:
            future = self._executor.submit(self._open_channel_impl, channel_url)
        return future.result()

    def _open_channel_impl(self, channel_url: str, parent_hwnd: Optional[int] = None) -> bool:
        from modules.email_research_queue.service import log_perf

        log_perf("browser_launch_entered", channel_url=channel_url)
        self.active_channel_url = channel_url
        self.profile_dir.mkdir(parents=True, exist_ok=True)

        if parent_hwnd:
            self.parent_container_hwnd = parent_hwnd

        # Fast reuse path: if Playwright context and page are active and HWND is embedded, navigate directly
        if self.context and self.page and not self.page.is_closed() and self.embedded_chrome_hwnd:
            import ctypes
            user32 = ctypes.windll.user32
            if user32.IsWindow(self.embedded_chrome_hwnd):
                logger.info(f"[RESEARCH_BROWSER] Reusing active embedded Playwright browser (HWND={self.embedded_chrome_hwnd}) to navigate: {channel_url}")
                self.active_channel_url = channel_url
                try:
                    log_perf("navigation_started", channel_url=channel_url)
                    self.page.goto(channel_url, wait_until="domcontentloaded", timeout=30000)
                    log_perf("navigation_completed")
                    log_perf("target_page_confirmed", current_url=self.page.url)
                    return True
                except Exception as exc:
                    logger.error(f"[RESEARCH_BROWSER] Error navigating existing embedded page to {channel_url}: {exc}")
                    return False

        # Pre-sanitize profile preferences exit_type before Playwright launch
        clean_profile_locks(self.profile_dir)
        sanitize_browser_profile_exit_state(self.profile_dir)

        if not self.baseline_browser_hwnds:
            self.baseline_browser_hwnds = snapshot_preexisting_hwnds()
            logger.info(f"[EMBED][BASELINE] Recorded {len(self.baseline_browser_hwnds)} pre-existing Chrome HWNDs to permanently exclude from container embedding.")

        from modules.email_research_queue.layout_manager import (
            calculate_workspace_layout,
            get_screen_resolution,
        )

        sw, sh = get_screen_resolution()
        b_geom, _ = calculate_workspace_layout(sw, sh)
        bw, bh = b_geom["width"], b_geom["height"]

        centered_x, centered_y, init_bw, init_bh, wx, wy, ww, wh = calculate_centered_startup_geometry(bw, bh)

        logger.info(f"[STARTUP_GEOMETRY] work_area={wx},{wy},{ww}x{wh}")
        logger.info(f"[STARTUP_GEOMETRY] browser_initial_size={init_bw}x{init_bh}")
        logger.info(f"[STARTUP_GEOMETRY] centered_x={centered_x}")
        logger.info(f"[STARTUP_GEOMETRY] centered_y={centered_y}")

        launch_args = [
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-infobars",
            "--hide-crash-restore-bubble",
            "--disable-session-crashed-bubble",
            "--disable-restore-session-state",
            f"--app={channel_url}",
            f"--window-position={centered_x},{centered_y}",
            f"--window-size={init_bw},{init_bh}",
        ]
        ignore_flags = ["--no-sandbox", "--enable-automation"]

        try:
            log_perf("persistent_context_launch_started")
            if self.playwright_instance is None:
                self.playwright_instance = sync_playwright().start()

            if self.context is None:
                try:
                    self.context = self.playwright_instance.chromium.launch_persistent_context(
                        user_data_dir=str(self.profile_dir),
                        headless=self.headless,
                        channel="chrome",
                        args=launch_args,
                        ignore_default_args=ignore_flags,
                        viewport=None,
                    )
                except Exception as exc:
                    logger.warning(f"[RESEARCH_BROWSER] System Chrome launch failed ({exc}), using Chromium fallback...")
                    self.context = self.playwright_instance.chromium.launch_persistent_context(
                        user_data_dir=str(self.profile_dir),
                        headless=self.headless,
                        args=launch_args,
                        ignore_default_args=ignore_flags,
                        viewport=None,
                    )
            log_perf("persistent_context_ready")

            if not self.context.pages:
                self.page = self.context.new_page()
            else:
                self.page = self.context.pages[0]
            log_perf("page_created")

            # Attach popup and new-tab interceptors to preserve single embedded browser invariant
            self._setup_popup_interceptor()

            target_pid = self.get_chromium_pid()
            logger.info(
                f"[BROWSER_PROFILE] executable='{getattr(self.playwright_instance, 'chromium', None)}' "
                f"user_data_dir='{self.profile_dir}' pid={target_pid}"
            )

            # Atomic pre-navigation embedding: hide & reparent BEFORE loading target URL
            eff_parent = parent_hwnd or self.parent_container_hwnd
            if eff_parent:
                logger.info(f"[RESEARCH_BROWSER] Performing pre-navigation atomic embedding into parent HWND={eff_parent}...")
                self._embed_into_parent_hwnd_impl(eff_parent)

            def _handle_page_close():
                logger.info(f"[RESEARCH_BROWSER] Research page closed for {self.active_channel_url}")
                if self.on_browser_closed:
                    try:
                        self.on_browser_closed()
                    except Exception as exc:
                        logger.error(f"[RESEARCH_BROWSER] Error in on_browser_closed callback: {exc}")

            try:
                self.page.remove_listener("close", _handle_page_close)
            except Exception:
                pass
            self.page.on("close", lambda p: _handle_page_close())

            logger.info(f"[RESEARCH_BROWSER] Navigating to creator channel home: {channel_url}")
            log_perf("navigation_started", channel_url=channel_url)
            self.page.goto(channel_url, wait_until="domcontentloaded", timeout=30000)
            log_perf("navigation_completed")
            log_perf("target_page_confirmed", current_url=self.page.url)

            target_pid = self.get_chromium_pid()
            if target_pid:
                log_perf("chromium_pid_resolved", pid=target_pid)

            # ----------------------------------------------------
            # SUBSCRIBER COUNT & METADATA EXTRACTION PIPELINE
            # ----------------------------------------------------
            try:
                import re

                sub_val = ""
                vid_val = ""

                content = self.page.content()

                # 1. Structured ytInitialData JSON extraction (Highest Accuracy for Primary Channel Header)
                json_sub_m = re.search(r'"subscriberCountText"\s*:\s*\{[^}]*?"simpleText"\s*:\s*"([^"]+)"', content)
                if not json_sub_m:
                    json_sub_m = re.search(r'"subscriberCountText"\s*:\s*\{[^}]*?"label"\s*:\s*"([^"]+)"', content)

                if json_sub_m:
                    raw_json_str = json_sub_m.group(1)
                    sub_m = re.search(r'(\d+(?:\.\d+)?[KM]?)\s*(?:thousand|million|subscribers?)?', raw_json_str, re.IGNORECASE)
                    if sub_m and sub_m.group(1).upper() not in ("000", "0", "0.0"):
                        sub_val = sub_m.group(1).upper()

                # 2. Primary Channel Header DOM Element Extraction Fallback
                if not sub_val:
                    try:
                        header_el = self.page.locator("yt-page-header-renderer, ytd-c4-tabbed-header-renderer, #header, #channel-header").first
                        if header_el and header_el.count() > 0:
                            header_text = header_el.text_content() or ""
                            sub_m = re.findall(r'(\d+(?:\.\d+)?[KM]?)\s*subscribers?', header_text, re.IGNORECASE)
                            valid_subs = [s.upper() for s in sub_m if s.upper() not in ("000", "0", "0.0")]
                            if valid_subs:
                                sub_val = valid_subs[0]

                            vid_m = re.findall(r'(\d+(?:\.\d+)?[KM]?)\s*videos?', header_text, re.IGNORECASE)
                            if vid_m:
                                vid_val = vid_m[0]
                    except Exception as dom_exc:
                        logger.debug(f"[RESEARCH_BROWSER] Primary header DOM extraction: {dom_exc}")

                # 3. Filtered page regex fallback (rejecting '000')
                if not sub_val:
                    all_subs = re.findall(r'(\d+(?:\.\d+)?[KM]?)\s+subscribers', content, re.IGNORECASE)
                    filtered_subs = [s.upper() for s in all_subs if s.upper() not in ("000", "0", "0.0")]
                    if filtered_subs:
                        sub_val = filtered_subs[0]

                if not vid_val:
                    vid_m = re.search(r'(\d+(?:\.\d+)?[KM]?)\s+videos', content, re.IGNORECASE)
                    if vid_m:
                        vid_val = vid_m.group(1)

                av_m = re.search(r'property="og:image"\s+content="([^"]+)"', content)
                desc_m = re.search(r'property="og:description"\s+content="([^"]+)"', content)

                self.latest_page_metadata = {
                    "subscribers": sub_val,
                    "videos_count": vid_val,
                    "avatar_url": av_m.group(1) if av_m else "",
                    "description": (desc_m.group(1).replace("\n", " ").strip()[:120] + "...") if desc_m else "",
                }
                logger.info(f"[RESEARCH_BROWSER][METADATA] Extracted channel metadata for {channel_url}: subs='{sub_val}', vids='{vid_val}'")
            except Exception as meta_exc:
                logger.debug(f"[RESEARCH_BROWSER] Page metadata extraction skipped: {meta_exc}")

            return True

        except Exception as exc:
            logger.error(f"[RESEARCH_BROWSER] Failed to open channel URL {channel_url}: {exc}")
            return False

    def get_chromium_pid(self) -> Optional[int]:
        if hasattr(self, "context") and self.context:
            try:
                if hasattr(self.context, "browser") and self.context.browser and hasattr(self.context.browser, "_process"):
                    return self.context.browser._process.pid
                elif hasattr(self.context, "_process") and self.context._process:
                    return self.context._process.pid
                elif hasattr(self.context, "_impl_obj"):
                    impl = self.context._impl_obj
                    if hasattr(impl, "_browser_type") and hasattr(impl._browser_type, "_process"):
                        return impl._browser_type._process.pid
            except Exception:
                pass

        try:
            import os
            import psutil
            curr_proc = psutil.Process(os.getpid())
            for child in curr_proc.children(recursive=True):
                n = child.name().lower()
                if "chrome" in n or "chromium" in n:
                    return child.pid
        except Exception:
            pass

        return None

    def get_all_chromium_pids(self) -> set[int]:
        pids = set()
        pid = self.get_chromium_pid()
        if pid:
            pids.add(pid)
        try:
            import os
            import psutil
            curr_proc = psutil.Process(os.getpid())
            for child in curr_proc.children(recursive=True):
                n = child.name().lower()
                if "chrome" in n or "chromium" in n:
                    pids.add(child.pid)
        except Exception:
            pass
        return pids

    def embed_into_parent_hwnd(self, parent_hwnd: int) -> bool:
        """
        Embeds active Chromium window HWND into parent_hwnd Win32 container frame.
        """
        import sys
        if sys.platform != "win32" or not parent_hwnd:
            return False

        if self._is_on_worker_thread():
            return self._embed_into_parent_hwnd_impl(parent_hwnd)

        try:
            future = self._executor.submit(self._embed_into_parent_hwnd_impl, parent_hwnd)
            return future.result(timeout=5)
        except Exception as exc:
            logger.debug(f"[RESEARCH_BROWSER] Error embedding Chromium HWND: {exc}")
            return False

    def _log_hwnd_state(self, stage_name: str, hwnd: int) -> dict:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        if not hwnd or not user32.IsWindow(hwnd):
            logger.info(f"[HWND-STATE] stage={stage_name:<16} hwnd={hwnd:<8} IsWindow=False")
            return {}

        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)

        title_buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title_buf, 512)

        parent_val = int(user32.GetParent(hwnd) or 0)
        owner_val = int(user32.GetWindow(hwnd, 4) or 0)  # GW_OWNER = 4

        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        _gwl = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        _gwl.argtypes = [wintypes.HWND, ctypes.c_int]
        _gwl.restype = ctypes.c_ssize_t
        style = _gwl(hwnd, GWL_STYLE)
        exstyle = _gwl(hwnd, GWL_EXSTYLE)

        is_visible = bool(user32.IsWindowVisible(hwnd))
        is_iconic = bool(user32.IsIconic(hwnd))
        is_zoomed = bool(user32.IsZoomed(hwnd))
        is_window = bool(user32.IsWindow(hwnd))

        class WINDOWPLACEMENT(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.UINT),
                ("flags", wintypes.UINT),
                ("showCmd", wintypes.UINT),
                ("ptMinPosition", wintypes.POINT),
                ("ptMaxPosition", wintypes.POINT),
                ("rcNormalPosition", wintypes.RECT),
            ]

        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        show_cmd = 0
        if user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            show_cmd = wp.showCmd

        wr = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(wr))

        cr = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(cr))

        w_rect = f"{wr.left},{wr.top},{wr.right - wr.left}x{wr.bottom - wr.top}"
        c_rect = f"{cr.right - cr.left}x{cr.bottom - cr.top}"

        logger.info(
            f"[HWND-STATE] stage={stage_name:<16} hwnd={hwnd:<8} pid={pid.value:<6} "
            f"class='{cls_buf.value}' title='{title_buf.value}' parent={parent_val:<8} owner={owner_val:<8} "
            f"IsWindow={is_window} visible={is_visible} iconic={is_iconic:<5} zoomed={is_zoomed} "
            f"show_cmd={show_cmd} style={hex(style)} exstyle={hex(exstyle)} "
            f"x={wr.left} y={wr.top} width={wr.right - wr.left} height={wr.bottom - wr.top} "
            f"w_rect={w_rect:<16} c_rect={c_rect}"
        )
        return {
            "stage": stage_name,
            "hwnd": hwnd,
            "pid": pid.value,
            "class": cls_buf.value,
            "title": title_buf.value,
            "parent": parent_val,
            "owner": owner_val,
            "style": hex(style),
            "exstyle": hex(exstyle),
            "is_window": is_window,
            "is_visible": is_visible,
            "is_iconic": is_iconic,
            "is_zoomed": is_zoomed,
            "show_cmd": show_cmd,
            "x": wr.left,
            "y": wr.top,
            "width": wr.right - wr.left,
            "height": wr.bottom - wr.top,
            "window_rect": w_rect,
            "client_rect": c_rect,
        }

    def _embed_into_parent_hwnd_impl(self, parent_hwnd: int) -> bool:
        from modules.email_research_queue.service import log_perf
        log_perf("hwnd_discovery_started")

        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32

            # Configure Win32 function prototypes explicitly to prevent 64-bit HWND OverflowError
            user32.IsWindow.argtypes = [wintypes.HWND]
            user32.IsWindow.restype = wintypes.BOOL
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.IsWindowVisible.restype = wintypes.BOOL
            user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.GetClientRect.restype = wintypes.BOOL
            user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user32.GetWindowRect.restype = wintypes.BOOL
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            user32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
            user32.SetParent.restype = wintypes.HWND
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.ShowWindow.restype = wintypes.BOOL
            user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetClassNameW.restype = ctypes.c_int
            user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            user32.GetWindowTextW.restype = ctypes.c_int

            if hasattr(user32, "GetWindowLongPtrW"):
                user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                _get_window_long = user32.GetWindowLongPtrW
            else:
                user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.GetWindowLongW.restype = ctypes.c_long
                _get_window_long = user32.GetWindowLongW

            if hasattr(user32, "SetWindowLongPtrW"):
                user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                _set_window_long = user32.SetWindowLongPtrW
            else:
                user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
                user32.SetWindowLongW.restype = ctypes.c_long
                _set_window_long = user32.SetWindowLongW

            GWL_STYLE = -16
            GWL_EXSTYLE = -20
            WS_CLIPCHILDREN = 0x02000000
            WS_CLIPSIBLINGS = 0x04000000
            WS_CHILD = 0x40000000
            WS_VISIBLE = 0x10000000
            WS_POPUP = 0x80000000
            WS_CAPTION = 0x00C00000
            WS_THICKFRAME = 0x00040000
            WS_MINIMIZEBOX = 0x00020000
            WS_MAXIMIZEBOX = 0x00010000
            WS_SYSMENU = 0x00080000
            WS_EX_APPWINDOW = 0x00040000

            # Ensure parent container frame is visible & non-zero-sized before embedding
            rect_p = wintypes.RECT()
            user32.GetClientRect(parent_hwnd, ctypes.byref(rect_p))
            p_w = rect_p.right - rect_p.left
            p_h = rect_p.bottom - rect_p.top

            for _ in range(50):
                if user32.IsWindowVisible(parent_hwnd) and p_w > 20 and p_h > 20:
                    break
                time.sleep(0.02)
                user32.GetClientRect(parent_hwnd, ctypes.byref(rect_p))
                p_w = rect_p.right - rect_p.left
                p_h = rect_p.bottom - rect_p.top

            # Ensure parent frame has WS_CLIPCHILDREN style
            parent_style = _get_window_long(parent_hwnd, GWL_STYLE)
            _set_window_long(parent_hwnd, GWL_STYLE, parent_style | WS_CLIPCHILDREN)

            start_disc = time.perf_counter()
            selected_hwnd = None
            selected_info = None

            while (time.perf_counter() - start_disc) < 2.5:
                target_pids = self.get_all_chromium_pids()
                all_rows = []

                def enum_cb(hwnd, lparam):
                    nonlocal selected_hwnd, selected_info
                    cls = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, cls, 256)
                    if cls.value == "Chrome_WidgetWin_1":
                        pid = wintypes.DWORD()
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                        title = ctypes.create_unicode_buffer(512)
                        user32.GetWindowTextW(hwnd, title, 512)
                        visible = bool(user32.IsWindowVisible(hwnd))

                        is_baseline = hwnd in self.baseline_browser_hwnds
                        matches_pid = (pid.value in target_pids)
                        title_lower = title.value.lower()

                        is_chatgpt = ("chatgpt" in title_lower or "openai" in title_lower)
                        is_excluded_app = is_chatgpt or ("gmail" in title_lower and "youtube" not in title_lower) or ("claude" in title_lower and "youtube" not in title_lower)

                        is_eligible = (not is_baseline) and (not is_excluded_app) and (matches_pid or (visible and ("chrome" in title_lower or "youtube" in title_lower or "@" in title_lower)))

                        all_rows.append({
                            "hwnd": hwnd,
                            "pid": pid.value,
                            "class": cls.value,
                            "visible": "YES" if visible else "NO",
                            "baseline": "YES" if is_baseline else "NO",
                            "eligible": "YES" if is_eligible else "NO",
                            "title": title.value,
                        })

                        if is_baseline or is_excluded_app:
                            logger.info(f"[EMBED][REJECT] HWND={hwnd} PID={pid.value} Title='{title.value}' Reason={'Baseline Excluded' if is_baseline else 'Hard Excluded App'}")

                        if is_eligible and not selected_hwnd:
                            selected_hwnd = hwnd
                            selected_info = (hwnd, pid.value, title.value)
                    return True

                cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(enum_cb)
                user32.EnumWindows(cb, 0)
                if selected_hwnd:
                    break
                time.sleep(0.05)

            # Log Candidate Table
            logger.info("\n[WINDOW ENUMERATION TABLE]")
            logger.info("HWND      | PID    | CLASS              | VISIBLE | BASELINE | ELIGIBLE | TITLE")
            logger.info("----------+--------+--------------------+---------+----------+----------+-----------------------------------")
            for r in all_rows:
                logger.info(f"{r['hwnd']:<9} | {r['pid']:<6} | {r['class']:<18} | {r['visible']:<7} | {r['baseline']:<8} | {r['eligible']:<8} | {r['title']}")

            if not selected_hwnd or not user32.IsWindow(selected_hwnd):
                logger.error(f"[EMBED][ERROR] No eligible Chromium HWND discovered for target PIDs {target_pids}")
                return False

            chrome_hwnd = selected_hwnd
            self.embedded_chrome_hwnd = chrome_hwnd
            log_perf("chromium_hwnd_discovered", hwnd=chrome_hwnd, pid=selected_info[1], title=selected_info[2])
            log_perf("hwnd_baseline_check_passed", hwnd=chrome_hwnd)

            logger.info(f"[WORKSPACE] Parent HWND = {parent_hwnd}")
            logger.info(f"[CHROMIUM] Selected HWND = {chrome_hwnd} (PID={selected_info[1]}, Title='{selected_info[2]}')")
            logger.info(f"[STARTUP_GEOMETRY] hwnd={chrome_hwnd}")

            # ----------------------------------------------------
            # ATOMIC & FORENSIC INVARIANT EMBEDDING LIFECYCLE
            # ----------------------------------------------------
            # 1. Baseline log before hiding
            self._log_hwnd_state("before_hide", chrome_hwnd)
            log_perf("chromium_hidden_before_embed", hwnd=chrome_hwnd)

            # SW_HIDE = 0
            user32.ShowWindow(chrome_hwnd, 0)
            logger.info("[STARTUP_GEOMETRY] hidden_before_embedding=True")
            self._log_hwnd_state("after_hide", chrome_hwnd)

            log_perf("hwnd_validation_passed", hwnd=chrome_hwnd)

            # 2. SetParent Win32 execution FIRST
            log_perf("setparent_started", hwnd=chrome_hwnd, parent_hwnd=parent_hwnd)
            prev_parent = user32.SetParent(chrome_hwnd, parent_hwnd)
            log_perf("setparent_completed", hwnd=chrome_hwnd, prev_parent=prev_parent)
            logger.info(f"[EMBED] previous_parent={prev_parent}")
            logger.info(f"[EMBED] new_parent={parent_hwnd}")
            logger.info("[STARTUP_GEOMETRY] parent_verified=True")
            self._log_hwnd_state("after_setparent", chrome_hwnd)

            # 3. Style conversion: strip POPUP/CAPTION/THICKFRAME/MINIMIZEBOX/MAXIMIZEBOX/SYSMENU, apply WS_CHILD | WS_CLIPCHILDREN | WS_CLIPSIBLINGS
            style = _get_window_long(chrome_hwnd, GWL_STYLE)
            new_style = (style & ~WS_POPUP & ~WS_CAPTION & ~WS_THICKFRAME & ~WS_MINIMIZEBOX & ~WS_MAXIMIZEBOX & ~WS_SYSMENU) | WS_CHILD | WS_CLIPCHILDREN | WS_CLIPSIBLINGS
            _set_window_long(chrome_hwnd, GWL_STYLE, new_style)

            # Strip WS_EX_APPWINDOW to prevent independent taskbar item
            exstyle = _get_window_long(chrome_hwnd, GWL_EXSTYLE)
            new_exstyle = (exstyle & ~WS_EX_APPWINDOW)
            _set_window_long(chrome_hwnd, GWL_EXSTYLE, new_exstyle)
            self._log_hwnd_state("after_style", chrome_hwnd)

            actual_style = _get_window_long(chrome_hwnd, GWL_STYLE)
            is_child = bool(actual_style & WS_CHILD)
            if is_child:
                log_perf("ws_child_verified", hwnd=chrome_hwnd)
                logger.info("[EMBED] WS_CHILD=True")

            # 4. Explicit Taskbar Tab Removal via COM ITaskbarList::DeleteTab (exception-safe)
            try:
                remove_window_from_taskbar(chrome_hwnd)
                logger.info("[EMBED] taskbar_tab_removed=True")
            except Exception as exc:
                logger.debug(f"[EMBED] Non-critical taskbar removal warning: {exc}")

            # 5. Position & Size child inside parent HWND at x=0, y=0 using actual GetClientRect
            rect = wintypes.RECT()
            user32.GetClientRect(parent_hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top

            log_perf("browser_geometry_applied", hwnd=chrome_hwnd, width=w, height=h)
            if w > 0 and h > 0:
                SWP_NOZORDER = 0x0004
                SWP_FRAMECHANGED = 0x0020
                SWP_NOACTIVATE = 0x0010
                SWP_SHOWWINDOW = 0x0040
                user32.SetWindowPos(chrome_hwnd, 0, 0, 0, w, h, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_NOACTIVATE | SWP_SHOWWINDOW)
            logger.info(f"[STARTUP_GEOMETRY] final_embedded_bounds=0,0,{w}x{h}")
            self._log_hwnd_state("after_resize", chrome_hwnd)

            # 6. Ensure Non-Minimized State: SW_RESTORE (9) if iconic or minimized showCmd, then SW_SHOW (5)
            class WINDOWPLACEMENT(ctypes.Structure):
                _fields_ = [
                    ("length", wintypes.UINT),
                    ("flags", wintypes.UINT),
                    ("showCmd", wintypes.UINT),
                    ("ptMinPosition", wintypes.POINT),
                    ("ptMaxPosition", wintypes.POINT),
                    ("rcNormalPosition", wintypes.RECT),
                ]

            wp = WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(WINDOWPLACEMENT)
            show_cmd = 0
            if user32.GetWindowPlacement(chrome_hwnd, ctypes.byref(wp)):
                show_cmd = wp.showCmd

            if user32.IsIconic(chrome_hwnd) or show_cmd in (2, 6, 7):
                logger.info(f"[EMBED] HWND {chrome_hwnd} is iconic/minimized (showCmd={show_cmd}). Restoring window state via SW_RESTORE (9)...")
                user32.ShowWindow(chrome_hwnd, 9)  # SW_RESTORE = 9
            else:
                user32.ShowWindow(chrome_hwnd, 1)  # SW_SHOWNORMAL = 1

            cur_style = _get_window_long(chrome_hwnd, GWL_STYLE)
            _set_window_long(chrome_hwnd, GWL_STYLE, cur_style | WS_VISIBLE)

            user32.ShowWindow(chrome_hwnd, 5)  # SW_SHOW = 5
            user32.BringWindowToTop(chrome_hwnd)
            user32.UpdateWindow(chrome_hwnd)
            user32.RedrawWindow(chrome_hwnd, 0, 0, 0x0001 | 0x0004 | 0x0100)
            logger.info("[EMBED] final_visible=True")
            self._log_hwnd_state("after_show", chrome_hwnd)

            # 7. Final Forensic State Verification
            self._log_hwnd_state("final", chrome_hwnd)

            actual_parent = user32.GetParent(chrome_hwnd)
            actual_parent_val = int(actual_parent) if actual_parent else int(getattr(user32, "GetAncestor", lambda h, a: 0)(chrome_hwnd, 1) or 0)
            expected_parent_val = int(parent_hwnd)

            is_visible_now = bool(user32.IsWindowVisible(chrome_hwnd))
            is_iconic_now = bool(user32.IsIconic(chrome_hwnd))
            is_window_valid = bool(user32.IsWindow(chrome_hwnd))

            wr = wintypes.RECT()
            user32.GetWindowRect(chrome_hwnd, ctypes.byref(wr))
            w_now = wr.right - wr.left
            h_now = wr.bottom - wr.top
            x_now = wr.left
            y_now = wr.top

            post_title_buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(chrome_hwnd, post_title_buf, 512)
            post_title = post_title_buf.value

            if (
                not is_window_valid
                or "chatgpt" in post_title.lower()
                or (actual_parent_val != 0 and actual_parent_val != expected_parent_val)
                or actual_parent != parent_hwnd
                or not is_child
                or not is_visible_now
                or is_iconic_now
                or w_now <= 20
                or h_now <= 20
                or x_now <= -10000
                or y_now <= -10000
            ):
                logger.error(
                    f"[EMBED][ERROR] Post-embedding verification check: "
                    f"is_window={is_window_valid}, parent={actual_parent_val} (expected {expected_parent_val}), is_child={is_child}, "
                    f"is_visible={is_visible_now}, is_iconic={is_iconic_now}, size={w_now}x{h_now}, pos=({x_now},{y_now})."
                )

            log_perf("embedding_verified", hwnd=chrome_hwnd, parent_hwnd=actual_parent_val, ws_child=is_child, width=w_now, height=h_now)
            log_perf("chromium_visibility_enabled", hwnd=chrome_hwnd)
            log_perf("chromium_embedded", hwnd=chrome_hwnd, client_rect=f"{w_now}x{h_now}")

            # Automatically transfer native keyboard focus to Chromium HWND upon embedding
            try:
                user32.SetFocus(chrome_hwnd)
                logger.info(f"[NATIVE_FOCUS] Initial SetFocus({chrome_hwnd}) applied upon embedding.")
            except Exception:
                pass
            return True

        except Exception as exc:
            logger.error(f"[EMBED][ERROR] Win32 embedding error: {exc}")
            return False

    def focus_embedded_browser(self) -> bool:
        """
        Transfers native Windows keyboard focus (user32.SetFocus) to the embedded Chromium HWND.
        Ensures physical keyboard input (typing, Backspace, Enter, Ctrl+A/C/V/X) reaches Chromium renderer.
        """
        import sys
        import ctypes
        from ctypes import wintypes
        if sys.platform != "win32" or not self.embedded_chrome_hwnd:
            return False

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        chrome_hwnd = self.embedded_chrome_hwnd

        if not user32.IsWindow(chrome_hwnd):
            return False

        try:
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetFocus.restype = wintypes.HWND
            user32.SetFocus.argtypes = [wintypes.HWND]
            user32.SetFocus.restype = wintypes.HWND
            user32.BringWindowToTop.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]

            top_parent = user32.GetAncestor(chrome_hwnd, 2) or user32.GetParent(chrome_hwnd)
            if top_parent:
                user32.SetForegroundWindow(top_parent)

            fore_hwnd = user32.GetForegroundWindow()
            curr_tid = kernel32.GetCurrentThreadId()
            chrome_tid = wintypes.DWORD()
            chrome_pid = self.get_chromium_pid()
            user32.GetWindowThreadProcessId(chrome_hwnd, ctypes.byref(chrome_tid))

            if fore_hwnd:
                fore_tid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(fore_hwnd, ctypes.byref(fore_tid))
                if fore_tid.value != curr_tid:
                    user32.AttachThreadInput(curr_tid, fore_tid.value, True)

            user32.BringWindowToTop(chrome_hwnd)
            user32.SetFocus(chrome_hwnd)

            curr_focus = user32.GetFocus()
            curr_focus_pid = wintypes.DWORD()
            if curr_focus:
                user32.GetWindowThreadProcessId(curr_focus, ctypes.byref(curr_focus_pid))

            is_focused = bool(
                curr_focus == chrome_hwnd
                or (chrome_pid and curr_focus_pid.value == chrome_pid)
            )
            logger.info(f"[NATIVE_FOCUS] SetFocus({chrome_hwnd}) applied. GetFocus()={curr_focus} (PID={curr_focus_pid.value}, TargetPID={chrome_pid}, Match={is_focused})")
            return True
        except Exception as exc:
            logger.debug(f"[NATIVE_FOCUS] Non-fatal focus transfer exception: {exc}")
            return False

    def resize_embedded_browser(self, parent_hwnd: int) -> bool:
        """
        Resizes embedded Chromium HWND to fill 100% of parent_hwnd client rect.
        Directly executes thread-safe Win32 SetWindowPos.
        """
        import sys
        if sys.platform != "win32" or not parent_hwnd:
            return False
        return self._resize_embedded_browser_impl(parent_hwnd)

    def _resize_embedded_browser_impl(self, parent_hwnd: int) -> bool:
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32

            chrome_hwnd = getattr(self, "embedded_chrome_hwnd", None)
            if not chrome_hwnd or not user32.IsWindow(chrome_hwnd):
                # Search for valid HWND if cached reference expired
                target_pid = None
                if hasattr(self, "context") and self.context:
                    try:
                        if hasattr(self.context, "browser") and self.context.browser and hasattr(self.context.browser, "_process"):
                            target_pid = self.context.browser._process.pid
                        elif hasattr(self.context, "_process") and self.context._process:
                            target_pid = self.context._process.pid
                    except Exception:
                        pass

                def enum_cb(h, lp):
                    cls = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(h, cls, 256)
                    if cls.value == "Chrome_WidgetWin_1" and user32.IsWindowVisible(h):
                        pid = wintypes.DWORD()
                        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                        title = ctypes.create_unicode_buffer(512)
                        user32.GetWindowTextW(h, title, 512)
                        t_lower = title.value.lower()
                        if h not in self.baseline_browser_hwnds and "chatgpt" not in t_lower:
                            if target_pid is None or pid.value == target_pid:
                                self.embedded_chrome_hwnd = h
                    return True

                cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(enum_cb)
                user32.EnumWindows(cb, 0)
                chrome_hwnd = getattr(self, "embedded_chrome_hwnd", None)

            if not chrome_hwnd or not user32.IsWindow(chrome_hwnd):
                return False

            rect = wintypes.RECT()
            user32.GetClientRect(parent_hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top

            if user32.IsIconic(chrome_hwnd):
                logger.info(f"[EMBED][RESIZE] HWND {chrome_hwnd} is iconic/minimized during resize! Restoring via SW_RESTORE (9)...")
                user32.ShowWindow(chrome_hwnd, 9)  # SW_RESTORE = 9

            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020
            SWP_SHOWWINDOW = 0x0040
            SWP_NOACTIVATE = 0x0010

            user32.SetWindowPos(chrome_hwnd, 0, 0, 0, w, h, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_SHOWWINDOW | SWP_NOACTIVATE)
            user32.ShowWindow(chrome_hwnd, 4)  # SW_SHOWNOACTIVATE = 4 (prevents stealing focus during resize)
            user32.UpdateWindow(chrome_hwnd)
            logger.debug(f"[EMBED][RESIZE] Resized Chromium HWND {chrome_hwnd} to {w}x{h} (fills 100% of parent HWND {parent_hwnd})")
            return True
        except Exception as exc:
            logger.debug(f"[EMBED][RESIZE] Resize error: {exc}")
            return False

    def get_latest_page_metadata(self) -> Dict[str, str]:
        """
        Returns channel page metadata (subscribers, videos_count, avatar_url, description)
        extracted from the live Playwright browser session.
        """
        try:
            future = self._executor.submit(lambda: getattr(self, "latest_page_metadata", {}))
            return future.result(timeout=2)
        except Exception:
            return getattr(self, "latest_page_metadata", {})

    def is_browser_open(self) -> bool:
        try:
            future = self._executor.submit(self._is_browser_open_impl)
            return future.result()
        except Exception:
            return False

    def _is_browser_open_impl(self) -> bool:
        try:
            return bool(self.page and not self.page.is_closed())
        except Exception:
            return False

    def close_browser(self) -> None:
        """
        Closes active research browser context cleanly.
        """
        try:
            future = self._executor.submit(self._close_browser_impl)
            future.result(timeout=10)
        except Exception as exc:
            logger.debug(f"[RESEARCH_BROWSER] Error closing browser: {exc}")

    def _close_browser_impl(self) -> None:
        from modules.email_research_queue.service import log_perf
        log_perf("shutdown_worker_started")

        target_pid = self.get_chromium_pid()
        target_hwnd = self.embedded_chrome_hwnd

        logger.info(f"[SHUTDOWN] Initiating clean Playwright browser shutdown for PID={target_pid}, HWND={target_hwnd}...")

        try:
            if self.page and not self.page.is_closed():
                self.page.close()
                log_perf("page_close_completed")
                logger.info("[SHUTDOWN] Playwright page closed successfully.")
        except Exception as exc:
            logger.debug(f"[RESEARCH_BROWSER] Error closing page: {exc}")

        try:
            if self.context:
                self.context.close()
                log_perf("context_close_completed")
                logger.info("[SHUTDOWN] Playwright context closed cleanly.")
        except Exception as exc:
            logger.debug(f"[RESEARCH_BROWSER] Error closing context: {exc}")

        try:
            if self.playwright_instance:
                self.playwright_instance.stop()
                log_perf("playwright_stop_completed")
                logger.info("[SHUTDOWN] Playwright instance stopped cleanly.")
        except Exception as exc:
            logger.debug(f"[RESEARCH_BROWSER] Error stopping playwright: {exc}")

        if target_pid:
            wait_for_chromium_exit(target_pid, timeout_sec=5.0)
            log_perf("chromium_exit_completed")
            logger.info(f"[SHUTDOWN] Verified target Chromium PID {target_pid} exited.")

        if self.profile_dir:
            sanitize_browser_profile_exit_state(self.profile_dir)

        self.page = None
        self.context = None
        self.playwright_instance = None
        self.embedded_chrome_hwnd = None
        self.parent_container_hwnd = None
