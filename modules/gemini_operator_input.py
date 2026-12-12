"""Block desktop input to a Gemini worker while leaving DevTools automation and scrolling available."""

import ctypes
from ctypes import wintypes
import sys
import threading

from loguru import logger


class GeminiOperatorInputGuard:
    """Observe only the Chrome windows belonging to one running worker."""

    def __init__(self, browser_pids):
        self._pids = frozenset(browser_pids)
        self._ready = threading.Event()
        self._thread = None
        self._thread_id = None
        self._installed = False

    def start(self):
        if sys.platform != "win32" or not self._pids:
            return False
        self._thread = threading.Thread(target=self._listen, name="TAI-Gemini-Input", daemon=True)
        self._thread.start()
        return self._ready.wait(2.0) and self._installed

    def close(self):
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        if self._thread:
            self._thread.join(timeout=1.0)

    def _listen(self):
        import win32gui
        import win32process

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        result_type = ctypes.c_ssize_t
        hook_proc = ctypes.WINFUNCTYPE(result_type, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        install = user32.SetWindowsHookExW
        install.argtypes = (ctypes.c_int, hook_proc, wintypes.HINSTANCE, wintypes.DWORD)
        install.restype = wintypes.HHOOK
        call_next = user32.CallNextHookEx
        call_next.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        call_next.restype = result_type
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def belongs_to_worker(hwnd):
            if not hwnd:
                return False
            root = win32gui.GetAncestor(hwnd, 2)  # GA_ROOT
            return bool(root and win32process.GetWindowThreadProcessId(root)[1] in self._pids)

        @hook_proc
        def key_hook(code, message, data):
            if code == 0:
                try:
                    if belongs_to_worker(win32gui.GetForegroundWindow()):
                        # Allow switching apps. Closing Chrome can drop Gemini's unsaved response.
                        key = ctypes.cast(data, ctypes.POINTER(wintypes.DWORD))
                        is_alt_key = key[0] in (0x12, 0xA4, 0xA5)
                        is_window_shortcut = key[0] == 0x09 and bool(key[2] & 0x20)
                        if not is_alt_key and not is_window_shortcut:
                            return 1
                except Exception:
                    pass
            return call_next(None, code, message, data)

        @hook_proc
        def mouse_hook(code, message, data):
            # Ignore motion and leave both wheel directions available for inspection.
            if code == 0 and message not in (0x0200, 0x020A, 0x020E):
                try:
                    point = ctypes.cast(data, ctypes.POINTER(wintypes.POINT)).contents
                    if belongs_to_worker(win32gui.WindowFromPoint((point.x, point.y))):
                        return 1
                except Exception:
                    pass
            return call_next(None, code, message, data)

        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._thread_id = kernel32.GetCurrentThreadId()
        module = kernel32.GetModuleHandleW(None)
        keyboard = mouse = None
        try:
            keyboard = install(13, key_hook, module, 0)  # WH_KEYBOARD_LL
            mouse = install(14, mouse_hook, module, 0)  # WH_MOUSE_LL
            self._installed = bool(keyboard and mouse)
            self._ready.set()
            if self._installed:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    user32.DispatchMessageW(ctypes.byref(msg))
            else:
                logger.warning("[GEMINI_INPUT] Windows hooks could not be installed.")
        finally:
            if keyboard:
                user32.UnhookWindowsHookEx(keyboard)
            if mouse:
                user32.UnhookWindowsHookEx(mouse)
            self._installed = False
            self._ready.set()
