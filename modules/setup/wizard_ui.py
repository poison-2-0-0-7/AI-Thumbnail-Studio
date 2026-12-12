"""
wizard_ui.py
============
Interactive Tkinter First-Run Setup & Repair GUI Wizard for AI Thumbnail Studio (TAI).

Guides the user through system discovery, dependency installation, directory creation,
environment configuration, Chrome discovery, persistent profile creation, Titan Mail IMAP test,
Telegram Bot connection test, and pipeline health checks.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from typing import Any, Dict, Optional
from loguru import logger

from modules.setup.config_manager import update_env_variable
from modules.setup.orchestrator import SetupOrchestrator
from modules.setup.state_manager import SetupStateManager
from modules.setup.telegram_setup import configure_telegram_credentials, validate_telegram_bot_configuration
from modules.setup.titan_setup import configure_titan_password, validate_titan_mail_configuration


class SetupWizardGUI:
    """
    Tkinter First-Time Setup Wizard & Repair Interface.
    """

    def __init__(self, on_setup_complete_callback: Optional[Any] = None):
        self.orchestrator = SetupOrchestrator()
        self.on_setup_complete_callback = on_setup_complete_callback
        self.root: Optional[tk.Tk] = None
        self.is_busy = False

    def launch(self) -> None:
        """Launches the Setup Wizard GUI window."""
        self.root = tk.Tk()
        self.root.title("AI Thumbnail Studio — First-Run Setup & Repair Wizard")
        self.root.geometry("900x700+100+50")
        self.root.configure(bg="#0f172a")

        self._build_ui()
        self._run_quick_inspection_async()
        self.root.mainloop()

    def _build_ui(self) -> None:
        if not self.root:
            return

        # Top Banner Card
        banner = tk.Frame(self.root, bg="#1e293b", padx=20, pady=16, highlightbackground="#334155", highlightthickness=1)
        banner.pack(fill="x", padx=16, pady=(16, 10))

        lbl_title = tk.Label(banner, text="AI THUMBNAIL STUDIO", font=("Segoe UI", 16, "bold"), fg="#ffffff", bg="#1e293b")
        lbl_title.pack(anchor="w")

        lbl_subtitle = tk.Label(banner, text="FIRST-TIME SETUP & SYSTEM PROVISIONING WIZARD", font=("Segoe UI", 10, "bold"), fg="#38bdf8", bg="#1e293b")
        lbl_subtitle.pack(anchor="w", pady=(2, 0))

        lbl_desc = tk.Label(banner, text="Preparing this computer for TAI. Automatically verifying dependencies, Chrome, profiles, and services.", font=("Segoe UI", 9), fg="#94a3b8", bg="#1e293b")
        lbl_desc.pack(anchor="w", pady=(4, 0))

        # Main Scrollable Content Area
        container = tk.Frame(self.root, bg="#0f172a")
        container.pack(fill="both", expand=True, padx=16, pady=5)

        canvas = tk.Canvas(container, bg="#0f172a", highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        self.scroll_frame = tk.Frame(canvas, bg="#0f172a")

        self.scroll_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas_window = canvas.create_window((0, 0), window=self.scroll_frame, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(canvas_window, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # Status List Area
        self.status_card = tk.Frame(self.scroll_frame, bg="#1e293b", padx=16, pady=14, highlightbackground="#334155", highlightthickness=1)
        self.status_card.pack(fill="x", pady=(0, 10))

        lbl_status_head = tk.Label(self.status_card, text="SYSTEM PROVISIONING CHECKLIST", font=("Segoe UI", 10, "bold"), fg="#ffffff", bg="#1e293b")
        lbl_status_head.pack(anchor="w", pady=(0, 8))

        self.lbl_chk_sys = tk.Label(self.status_card, text="• System Hardware & OS Requirements: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_sys.pack(anchor="w", pady=2)

        self.lbl_chk_py = tk.Label(self.status_card, text="• Python 64-bit Environment & Pip: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_py.pack(anchor="w", pady=2)

        self.lbl_chk_deps = tk.Label(self.status_card, text="• Package Dependencies (requirements.txt): Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_deps.pack(anchor="w", pady=2)

        self.lbl_chk_dirs = tk.Label(self.status_card, text="• Workspace Directories: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_dirs.pack(anchor="w", pady=2)

        self.lbl_chk_chrome = tk.Label(self.status_card, text="• System Google Chrome Executable: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_chrome.pack(anchor="w", pady=2)

        self.lbl_chk_prof = tk.Label(self.status_card, text="• Module 0B Persistent Browser Profile: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_prof.pack(anchor="w", pady=2)

        self.lbl_chk_titan = tk.Label(self.status_card, text="• Titan Mail IMAP Outreach Integration: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_titan.pack(anchor="w", pady=2)

        self.lbl_chk_telegram = tk.Label(self.status_card, text="• Telegram Bot Integration: Checking...", font=("Segoe UI", 9), fg="#cbd5e1", bg="#1e293b")
        self.lbl_chk_telegram.pack(anchor="w", pady=2)

        # Action Buttons Footer Bar
        footer = tk.Frame(self.root, bg="#1e293b", padx=16, pady=12, highlightbackground="#334155", highlightthickness=1)
        footer.pack(fill="x", padx=16, pady=(0, 16))

        self.btn_run_setup = tk.Button(
            footer, text="🚀 RUN FULL SETUP", font=("Segoe UI", 10, "bold"), bg="#2563eb", fg="#ffffff",
            activebackground="#1d4ed8", activeforeground="#ffffff", relief="flat", bd=0, padx=12, pady=6, cursor="hand2", command=self._handle_run_full_setup
        )
        self.btn_run_setup.pack(side="left", padx=(0, 8))

        self.btn_repair = tk.Button(
            footer, text="🔧 REPAIR INSTALLATION", font=("Segoe UI", 10, "bold"), bg="#475569", fg="#ffffff",
            activebackground="#334155", activeforeground="#ffffff", relief="flat", bd=0, padx=12, pady=6, cursor="hand2", command=self._handle_repair
        )
        self.btn_repair.pack(side="left", padx=(0, 8))

        self.btn_auth_chrome = tk.Button(
            footer, text="🔐 OPEN LOGIN CHROME", font=("Segoe UI", 9, "bold"), bg="#0284c7", fg="#ffffff",
            activebackground="#0369a1", activeforeground="#ffffff", relief="flat", bd=0, padx=10, pady=6, cursor="hand2", command=self._handle_open_auth_chrome
        )
        self.btn_auth_chrome.pack(side="left", padx=(0, 8))

        self.btn_launch_tai = tk.Button(
            footer, text="✓ LAUNCH TAI WORKSPACE", font=("Segoe UI", 10, "bold"), bg="#16a34a", fg="#ffffff",
            activebackground="#15803d", activeforeground="#ffffff", relief="flat", bd=0, padx=14, pady=6, cursor="hand2", command=self._handle_launch_tai
        )
        self.btn_launch_tai.pack(side="right")

    def _run_quick_inspection_async(self) -> None:
        def _worker():
            res = self.orchestrator.run_all_setup_stages(auto_install_deps=False, send_telegram_test=False, run_browser_test=False)
            if self.root:
                self.root.after(0, lambda: self._update_ui_results(res))

        threading.Thread(target=_worker, daemon=True, name="setup_quick_inspect").start()

    def _update_ui_results(self, res: Dict[str, Any]) -> None:
        stages = res.get("stages", {})

        # System
        sys_info = stages.get("system_requirements", {})
        self.lbl_chk_sys.config(
            text=f"✓ System Requirements: {sys_info.get('os_release', 'Windows')} 64-bit, {sys_info.get('ram_gb', 0)}GB RAM" if sys_info.get("passed") else "✗ System Requirements: Check failed",
            fg="#22c55e" if sys_info.get("passed") else "#ef4444"
        )

        # Python
        py_info = stages.get("python_environment", {})
        self.lbl_chk_py.config(
            text=f"✓ Python Environment: Verified ({py_info.get('executable', '')})" if py_info.get("passed") else "✗ Python Environment: Error",
            fg="#22c55e" if py_info.get("passed") else "#ef4444"
        )

        # Dependencies
        dep_info = stages.get("dependencies", {})
        self.lbl_chk_deps.config(
            text="✓ Dependencies: All critical packages verified" if dep_info.get("passed") else f"⚠ Dependencies: Missing {len(dep_info.get('missing_modules', []))} packages",
            fg="#22c55e" if dep_info.get("passed") else "#f59e0b"
        )

        # Directories
        dir_info = stages.get("directories", {})
        self.lbl_chk_dirs.config(
            text="✓ Workspace Directories: All directories initialized" if dir_info.get("passed") else "✗ Workspace Directories: Failed creating folders",
            fg="#22c55e" if dir_info.get("passed") else "#ef4444"
        )

        # Chrome
        br_info = stages.get("browser_setup", {})
        self.lbl_chk_chrome.config(
            text=f"✓ System Google Chrome: Found at '{br_info.get('chrome_path', 'Path')}'" if br_info.get("chrome_found") else "✗ System Google Chrome: Executable not found",
            fg="#22c55e" if br_info.get("chrome_found") else "#ef4444"
        )

        # Profile
        self.lbl_chk_prof.config(
            text="✓ Module 0B Browser Profile: Ready & writable" if br_info.get("profile_ready") else "✗ Module 0B Browser Profile: Error initializing profile",
            fg="#22c55e" if br_info.get("profile_ready") else "#ef4444"
        )

        # Titan Mail
        titan_info = stages.get("titan_mail", {})
        self.lbl_chk_titan.config(
            text=f"✓ Titan Mail Integration: Authenticated ({titan_info.get('titan_email', '')})" if titan_info.get("auth_successful") else f"⚠ Titan Mail: {titan_info.get('titan_email', 'Unconfigured')} (Password required)",
            fg="#22c55e" if titan_info.get("auth_successful") else "#f59e0b"
        )

        # Telegram
        tg_info = stages.get("telegram_bot", {})
        self.lbl_chk_telegram.config(
            text=f"✓ Telegram Bot Integration: Authenticated (@{tg_info.get('bot_username', 'Bot')})" if tg_info.get("bot_authenticated") else "ℹ Telegram Bot: Optional / Not configured",
            fg="#22c55e" if tg_info.get("bot_authenticated") else "#94a3b8"
        )

    def _handle_run_full_setup(self) -> None:
        if self.is_busy:
            return
        self.is_busy = True
        self.btn_run_setup.config(state="disabled", text="⏳ RUNNING SETUP...")

        def _worker():
            res = self.orchestrator.run_all_setup_stages(auto_install_deps=True, send_telegram_test=True, run_browser_test=True)
            if self.root:
                self.root.after(0, lambda: self._on_setup_completed(res))

        threading.Thread(target=_worker, daemon=True, name="full_setup_worker").start()

    def _on_setup_completed(self, res: Dict[str, Any]) -> None:
        self.is_busy = False
        self.btn_run_setup.config(state="normal", text="🚀 RUN FULL SETUP")
        self._update_ui_results(res)

        if res.get("passed_all"):
            messagebox.showinfo("Setup Complete", "✓ AI Thumbnail Studio Setup completed successfully!\nAll required components are provisioned and verified.")
        else:
            messagebox.showwarning("Setup Warning", "Setup completed with warnings. Please review the checklist items above.")

    def _handle_repair(self) -> None:
        self._handle_run_full_setup()

    def _handle_open_auth_chrome(self) -> None:
        from modules.email_research_queue.auth_manager import Module0BAuthManager
        auth_mgr = Module0BAuthManager()
        ok = auth_mgr.start_authentication_browser()
        if ok:
            messagebox.showinfo("Authentication Chrome", "Real System Chrome window opened!\nPlease sign into your Google/YouTube, Instagram, Facebook, and X/Twitter accounts in the opened browser, then close Chrome.")

    def _handle_launch_tai(self) -> None:
        if self.root:
            r = self.root
            self.root = None
            try:
                r.withdraw()
                r.quit()
                r.destroy()
            except Exception:
                pass
            import gc
            gc.collect()
        if self.on_setup_complete_callback:
            self.on_setup_complete_callback()
