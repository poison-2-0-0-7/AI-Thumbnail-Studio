"""
controller_ui.py
================
Modern dark AI Thumbnail Studio dashboard UI for Creator Outreach Workspace.
Renders inside the RIGHT 30% screen panel with branded cards, logo,
progress bar, creator profile with genuine avatar, genuine original video thumbnail,
email input field, action buttons, and scrollable container.
"""

from __future__ import annotations

import io
import os
import re
import sys
import time
import urllib.request
import tkinter as tk
from pathlib import Path
from typing import Any, Optional, Tuple
from loguru import logger

from modules.config import PROJECT_ROOT
from modules.email_research_queue.service import EmailResearchQueueService, is_valid_email_syntax, log_perf, record_handoff_start


def load_logo_image(max_size: int = 38) -> Optional[Any]:
    """Loads and resizes user's AI Thumbnail Studio logo image with dark-theme background blending."""
    try:
        from PIL import Image, ImageTk
    except ImportError:
        return None

    possible_paths = [
        PROJECT_ROOT / "data" / "assets" / "logo.png",
    ]

    for path in possible_paths:
        if path.exists():
            try:
                img = Image.open(path).convert("RGBA")
                
                # Make white background pixels transparent so logo blends seamlessly into dark header
                if hasattr(img, "get_flattened_data"):
                    datas = img.get_flattened_data()
                else:
                    datas = list(img.getdata())

                new_data = []
                for pixel in datas:
                    if pixel[0] > 235 and pixel[1] > 235 and pixel[2] > 235:
                        new_data.append((30, 41, 59, 0))
                    else:
                        new_data.append(pixel)
                img.putdata(new_data)

                h = max_size
                w = int(img.width * (h / img.height))
                img_resized = img.resize((w, h), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(img_resized)
            except Exception as exc:
                logger.debug(f"[GUI] Failed to load logo from {path}: {exc}")
    return None


def load_channel_avatar(handle: str, avatar_url: str = "", target_size: int = 54) -> Optional[Any]:
    """
    Loads and resizes creator channel profile avatar into a polished circular mask.
    Strict cache key: data/cache/avatars/{clean_handle}.jpg.
    Never reuses another creator's avatar. Falls back gracefully to neutral letter avatar.
    """
    if not handle and not avatar_url:
        clean_key = "default_avatar"
    else:
        clean_key = re.sub(r"[^a-zA-Z0-9_]", "", handle or avatar_url)

    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:
        return None

    cache_dir = PROJECT_ROOT / "data" / "cache" / "avatars"
    cache_dir.mkdir(parents=True, exist_ok=True)
    local_cache = cache_dir / f"{clean_key}.jpg"

    img_raw = None

    # Step 1: Check local cache first
    if local_cache.exists() and local_cache.stat().st_size > 0:
        try:
            img_raw = Image.open(local_cache)
        except Exception:
            pass

    # Step 2: Fetch remote avatar URL if needed
    if img_raw is None and avatar_url:
        try:
            req = urllib.request.Request(avatar_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                data = resp.read()
            img_cand = Image.open(io.BytesIO(data))
            if img_cand.width > 20 and img_cand.height > 20:
                img_raw = img_cand
                try:
                    with open(local_cache, "wb") as f:
                        f.write(data)
                except Exception:
                    pass
        except Exception:
            pass

    # Step 3: Render circular cropped avatar
    s = max(40, target_size)
    if img_raw is not None:
        try:
            img_resized = img_raw.resize((s, s), Image.Resampling.LANCZOS).convert("RGBA")
            
            mask = Image.new("L", (s, s), 0)
            draw = ImageDraw.Draw(mask)
            draw.ellipse((0, 0, s, s), fill=255)
            img_resized.putalpha(mask)

            return ImageTk.PhotoImage(img_resized)
        except Exception as exc:
            logger.debug(f"[GUI] Avatar process error for {clean_key}: {exc}")

    # Graceful neutral circular fallback avatar
    try:
        fallback_img = Image.new("RGBA", (s, s), (30, 41, 59, 255))
        draw = ImageDraw.Draw(fallback_img)
        draw.ellipse((0, 0, s, s), fill=(139, 92, 246, 255)) # Purple badge fill
        
        mask = Image.new("L", (s, s), 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.ellipse((0, 0, s, s), fill=255)
        fallback_img.putalpha(mask)

        return ImageTk.PhotoImage(fallback_img)
    except Exception:
        return None


def load_creator_thumbnail(video_id: str, thumbnail_url: str = "", target_width: int = 320) -> Optional[Any]:
    """
    Loads exact genuine YouTube thumbnail specifically tied to video_id.
    Strict cache key: video_id -> original thumbnail file.
    Resolution order:
    1. Local downloaded thumbnail for video_id (data/qa/{video_id}/thumbnail.jpg, data/benchmark_data/{video_id}/src.jpg, data/cache/thumbnails/{video_id}.jpg)
    2. YouTube maxresdefault endpoint
    3. YouTube hqdefault endpoint
    4. YouTube sddefault endpoint
    """
    if not video_id:
        return None

    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:
        return None

    cache_dir = PROJECT_ROOT / "data" / "cache" / "thumbnails"
    cache_dir.mkdir(parents=True, exist_ok=True)
    local_cache = cache_dir / f"{video_id}.jpg"

    img_raw = None

    # Step 1: Check local cached files explicitly tied to this video_id
    local_qa_paths = [
        PROJECT_ROOT / "data" / "qa" / video_id / "thumbnail.jpg",
        PROJECT_ROOT / "data" / "benchmark_data" / video_id / "src.jpg",
        local_cache,
    ]

    for p in local_qa_paths:
        if p.exists() and p.stat().st_size > 0:
            try:
                img_raw = Image.open(p)
                break
            except Exception:
                pass

    # Step 2: Fetch from public YouTube endpoints strictly tied to video_id
    if img_raw is None:
        urls_to_try = [
            f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
            f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
            f"https://img.youtube.com/vi/{video_id}/sddefault.jpg",
            thumbnail_url if (thumbnail_url and video_id in thumbnail_url) else "",
        ]
        for u in urls_to_try:
            if not u:
                continue
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    data = resp.read()
                img_candidate = Image.open(io.BytesIO(data))
                if img_candidate.width > 50 and img_candidate.height > 50:
                    img_raw = img_candidate
                    try:
                        with open(local_cache, "wb") as f:
                            f.write(data)
                    except Exception:
                        pass
                    break
            except Exception:
                pass

    if img_raw is not None:
        try:
            w = max(200, target_width)
            h = int(w * 9 / 16)
            img_resized = img_raw.resize((w, h), Image.Resampling.LANCZOS).convert("RGBA")

            # Apply rounded corner container mask
            mask = Image.new("L", (w, h), 0)
            draw = ImageDraw.Draw(mask)
            draw.rounded_rectangle([(0, 0), (w, h)], radius=8, fill=255)
            img_resized.putalpha(mask)

            return ImageTk.PhotoImage(img_resized)
        except Exception as exc:
            logger.debug(f"[GUI] Thumbnail process error for {video_id}: {exc}")

    return None


class EmailResearchControllerGUI:

    def __init__(self, service: EmailResearchQueueService) -> None:
        self.service = service
        self.root: Optional[Any] = None
        self.entry_email: Optional[Any] = None
        self.label_creator_counter: Optional[Any] = None
        self.label_creator_name: Optional[Any] = None
        self.label_handle: Optional[Any] = None
        self.label_sub_count: Optional[Any] = None
        self.label_category: Optional[Any] = None
        self.label_description: Optional[Any] = None
        self.label_status: Optional[Any] = None
        self.label_summary: Optional[Any] = None
        self.progress_canvas: Optional[Any] = None
        self.thumbnail_label: Optional[Any] = None
        self.avatar_label: Optional[Any] = None
        self.lbl_video_title: Optional[Any] = None
        self.source_var: Optional[Any] = None
        self.source_combo: Optional[Any] = None
        self.entry_notes: Optional[Any] = None
        self._internal_evidence: str = ""
        self.btn_skip: Optional[Any] = None

        self.logo_img_tk: Optional[Any] = None
        self.avatar_img_tk: Optional[Any] = None
        self.thumb_img_tk: Optional[Any] = None
        self._has_placeholder: bool = True
        self._placeholder_text: str = "Enter a public/business contact email..."
        self._current_displayed_video_id: str = ""

    def start(self) -> None:
        """Starts the modern dark AI Thumbnail Studio Creator Outreach Workspace window."""
        try:
            import tkinter as tk
            from tkinter import ttk
        except ImportError:
            logger.warning("[GUI] Tkinter not available. Falling back to CLI controller.")
            cli = EmailResearchControllerCLI(self.service)
            cli.start()
            return

        log_perf("workspace_start_requested")
        record_handoff_start()
        item, summary = self.service.get_fast_candidate_item()

        from modules.email_research_queue.layout_manager import (
            calculate_workspace_layout,
            get_screen_resolution,
        )

        sw, sh = get_screen_resolution()
        b_geom, c_geom = calculate_workspace_layout(sw, sh)
        wrap_w = max(220, c_geom["width"] - 110)

        full_w = sw
        full_h = max(500, sh - 40)

        self.root = tk.Tk()
        log_perf("tk_root_created")
        self.root.title("AI Thumbnail Studio — Creator Outreach Workspace")
        self.root.geometry(f"{full_w}x{full_h}+0+0")
        self.root.configure(bg="#0f172a")
        self.root.resizable(True, True)

        # Unified Workspace Container Frame
        main_workspace = tk.Frame(self.root, bg="#0f172a")
        main_workspace.pack(fill="both", expand=True)

        # LEFT PANE: Embedded Playwright Chromium Container
        self.left_browser_container = tk.Frame(main_workspace, bg="#0b0f19", width=b_geom["width"])
        self.left_browser_container.pack(side="left", fill="both", expand=True)

        # TOP NAVIGATION TOOLBAR (Compact Native Tkinter Controls)
        self.toolbar_frame = tk.Frame(self.left_browser_container, bg="#1e293b", height=38)
        self.toolbar_frame.pack(side="top", fill="x")
        self.toolbar_frame.pack_propagate(False)

        btn_style = {
            "bg": "#334155",
            "fg": "#f8fafc",
            "activebackground": "#475569",
            "activeforeground": "#ffffff",
            "font": ("Segoe UI", 9, "bold"),
            "bd": 0,
            "padx": 10,
            "pady": 4,
            "cursor": "hand2",
        }

        self.btn_back = tk.Button(self.toolbar_frame, text="← Back", command=self._on_nav_back_click, **btn_style)
        self.btn_back.pack(side="left", padx=(8, 4), pady=4)

        self.btn_forward = tk.Button(self.toolbar_frame, text="→ Forward", command=self._on_nav_forward_click, **btn_style)
        self.btn_forward.pack(side="left", padx=4, pady=4)

        self.btn_reload = tk.Button(self.toolbar_frame, text="⟳ Reload", command=self._on_nav_reload_click, **btn_style)
        self.btn_reload.pack(side="left", padx=4, pady=4)

        self.lbl_url_var = tk.StringVar(value=getattr(item, "channel_url", "https://www.youtube.com"))
        self.entry_url = tk.Entry(
            self.toolbar_frame,
            textvariable=self.lbl_url_var,
            bg="#0f172a",
            fg="#f8fafc",
            insertbackground="#f8fafc",
            selectbackground="#3b82f6",
            selectforeground="#ffffff",
            font=("Segoe UI", 9),
            bd=0,
            highlightthickness=1,
            highlightbackground="#334155",
        )
        self.entry_url.pack(side="left", fill="x", expand=True, padx=(8, 12), pady=4)
        self.entry_url.config(state="normal")

        # URL Entry Event Bindings (Editable Address Bar UX)
        def _on_url_entry_click(event=None):
            self.entry_url.focus_set()
            return None

        def _on_url_enter(event=None):
            raw_text = self.entry_url.get().strip()
            if not raw_text:
                return "break"
            target_url = raw_text
            if not target_url.startswith(("http://", "https://")):
                target_url = f"https://{target_url}"
            try:
                self.root.focus_set()
            except Exception:
                pass
            self._execute_address_bar_navigation(target_url)
            return "break"

        def _on_url_escape(event=None):
            curr_url = self.service.get_current_url() if self.service else getattr(item, "channel_url", "https://www.youtube.com")
            self.lbl_url_var.set(curr_url)
            try:
                self.entry_url.selection_clear()
                self.root.focus_set()
            except Exception:
                pass
            return "break"

        def _on_ctrl_l(event=None):
            try:
                self.entry_url.config(state="normal")
                self.entry_url.focus_force()
                self.entry_url.selection_range(0, tk.END)
                self.entry_url.icursor(tk.END)
            except Exception as exc:
                logger.debug(f"[GUI] Error handling Ctrl+L: {exc}")
            return "break"

        def _on_url_select_all(event=None):
            try:
                self.entry_url.selection_range(0, tk.END)
                self.entry_url.icursor(tk.END)
                return "break"
            except Exception:
                pass

        def _on_url_paste(event=None):
            try:
                clip = self.root.clipboard_get()
                if clip:
                    clean_clip = clip.strip()
                    if self.entry_url.selection_present():
                        self.entry_url.delete(tk.SEL_FIRST, tk.SEL_LAST)
                    self.entry_url.insert(tk.INSERT, clean_clip)
                return "break"
            except Exception:
                pass

        self.entry_url.bind("<Button-1>", _on_url_entry_click)
        self.entry_url.bind("<Return>", _on_url_enter)
        self.entry_url.bind("<KP_Enter>", _on_url_enter)
        self.entry_url.bind("<Escape>", _on_url_escape)
        self.entry_url.bind("<Control-l>", _on_ctrl_l)
        self.entry_url.bind("<Control-L>", _on_ctrl_l)
        self.entry_url.bind("<Control-a>", _on_url_select_all)
        self.entry_url.bind("<Control-A>", _on_url_select_all)
        self.entry_url.bind("<Control-v>", _on_url_paste)
        self.entry_url.bind("<Control-V>", _on_url_paste)
        self.entry_url.bind("<Shift-Insert>", _on_url_paste)
        self.entry_url.bind("<Tab>", lambda e: (self.entry_email.focus_set() if hasattr(self, "entry_email") and self.entry_email else None, "break")[1])
        self.entry_url.bind("<Shift-Tab>", lambda e: (self.btn_reopen.focus_set() if hasattr(self, "btn_reopen") and self.btn_reopen else None, "break")[1])
        self.entry_url.bind("<ISO_Left_Tab>", lambda e: (self.btn_reopen.focus_set() if hasattr(self, "btn_reopen") and self.btn_reopen else None, "break")[1])

        try:
            self.root.bind("<Control-l>", _on_ctrl_l)
            self.root.bind("<Control-L>", _on_ctrl_l)
        except Exception:
            pass

        # BROWSER SURFACE FRAME (Below Toolbar — Holds Embedded Chromium HWND)
        self.browser_surface_frame = tk.Frame(self.left_browser_container, bg="#0b0f19")
        self.browser_surface_frame.pack(side="bottom", fill="both", expand=True)

        self.browser_placeholder_label = tk.Label(
            self.browser_surface_frame,
            text="Loading YouTube...",
            font=("Segoe UI", 12, "italic"),
            fg="#64748b",
            bg="#0b0f19",
        )
        self.browser_placeholder_label.place(relx=0.5, rely=0.5, anchor="center")

        # RIGHT PANE: Native AI Thumbnail Studio Control Panel
        self.right_control_container = tk.Frame(main_workspace, bg="#0f172a", width=c_geom["width"])
        self.right_control_container.pack(side="right", fill="both")

        log_perf("workspace_shell_created", width=full_w, height=full_h)

        def _on_browser_ready_callback():
            log_perf("workspace_ready")
            log_perf("workspace_browser_ready")
            if hasattr(self, "browser_placeholder_label") and self.browser_placeholder_label:
                try:
                    self.browser_placeholder_label.place_forget()
                except Exception as exc:
                    logger.debug(f"[GUI] Failed to unplace browser placeholder label: {exc}")
            user_has_input_focus = False
            if getattr(self, "root", None):
                try:
                    focused = self.root.focus_get()
                    if focused in (getattr(self, "entry_email", None), getattr(self, "entry_url", None)):
                        user_has_input_focus = True
                except Exception:
                    pass

            if not user_has_input_focus and self.service and getattr(self.service, "browser_launcher", None):
                try:
                    self.service.browser_launcher.focus_embedded_browser()
                except Exception:
                    pass
            if self.root:
                self.root.after(0, lambda: self._update_ui_state(self.service.current_item, self.service.get_summary()))
                self.root.after(0, self._sync_browser_toolbar_state)
                self.root.after(0, self._update_auth_status_ui)

        def _on_browser_frame_configure(event):
            if self.service and getattr(self.service, "browser_launcher", None):
                surf_hwnd = self.browser_surface_frame.winfo_id()
                if event.width > 20 and event.height > 20:
                    self.service.browser_launcher.resize_embedded_browser(surf_hwnd)

        def _on_browser_surface_click(event=None):
            if self.service and getattr(self.service, "browser_launcher", None):
                try:
                    self.service.browser_launcher.focus_embedded_browser()
                except Exception:
                    pass
            return None

        self.browser_surface_frame.bind("<Configure>", _on_browser_frame_configure)
        self.browser_surface_frame.bind("<Button-1>", _on_browser_surface_click)
        self.left_browser_container.bind("<Button-1>", _on_browser_surface_click)

        canvas = tk.Canvas(self.right_control_container, bg="#0f172a", highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.right_control_container, orient="vertical", command=canvas.yview)
        scroll_frame = tk.Frame(canvas, bg="#0f172a", padx=14, pady=12)

        scroll_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas_window = canvas.create_window((0, 0), window=scroll_frame, anchor="nw")

        def _on_canvas_configure(event):
            canvas.itemconfig(canvas_window, width=event.width)
        canvas.bind("<Configure>", _on_canvas_configure)

        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # ----------------------------------------------------
        # 1. HEADER CARD (Branding & Progress)
        # ----------------------------------------------------
        header_card = tk.Frame(scroll_frame, bg="#1e293b", highlightbackground="#334155", highlightthickness=1, padx=12, pady=10)
        header_card.pack(fill="x", pady=(0, 10))

        header_top_frame = tk.Frame(header_card, bg="#1e293b")
        header_top_frame.pack(fill="x")

        # Studio Logo Badge
        logo_tk = load_logo_image(max_size=28)
        if logo_tk:
            self.logo_img_tk = logo_tk
            lbl_logo = tk.Label(header_top_frame, image=self.logo_img_tk, bg="#1e293b")
            lbl_logo.pack(side="left", padx=(0, 8))

        lbl_title = tk.Label(header_top_frame, text="AI THUMBNAIL STUDIO", font=("Segoe UI", 12, "bold"), fg="#ffffff", bg="#1e293b")
        lbl_title.pack(side="left", anchor="w")

        btn_repair_launch = tk.Button(
            header_top_frame,
            text="⚙ Setup",
            font=("Segoe UI", 7, "bold"),
            bg="#334155",
            fg="#94a3b8",
            activebackground="#475569",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=6,
            pady=2,
            cursor="hand2",
            command=self._handle_open_setup_wizard,
        )
        btn_repair_launch.pack(side="left", padx=(8, 0))

        self.label_creator_counter = tk.Label(header_top_frame, text="Creator 1 / 1", font=("Segoe UI", 9, "bold"), fg="#8b5cf6", bg="#1e293b")
        self.label_creator_counter.pack(side="right", anchor="e")

        lbl_subtitle = tk.Label(header_card, text="CREATOR OUTREACH WORKSPACE", font=("Segoe UI", 8, "bold"), fg="#94a3b8", bg="#1e293b")
        lbl_subtitle.pack(anchor="w", pady=(2, 6))

        self.progress_canvas = tk.Canvas(header_card, bg="#334155", height=5, highlightthickness=0)
        self.progress_canvas.pack(fill="x", pady=(2, 6))

        self.label_summary = tk.Label(header_card, text="FOUND 0   |   REJECTED 0   |   REMAINING 1", font=("Segoe UI", 8), fg="#cbd5e1", bg="#1e293b")
        self.label_summary.pack(anchor="w")

        # ----------------------------------------------------
        # 2. CREATOR PROFILE CARD
        # ----------------------------------------------------
        creator_card = tk.Frame(scroll_frame, bg="#1e293b", highlightbackground="#334155", highlightthickness=1, padx=12, pady=10)
        creator_card.pack(fill="x", pady=(0, 10))

        card_sec1_top = tk.Frame(creator_card, bg="#1e293b")
        card_sec1_top.pack(fill="x", pady=(0, 6))

        lbl_card_sec1 = tk.Label(card_sec1_top, text="CREATOR PROFILE", font=("Segoe UI", 8, "bold"), fg="#8b5cf6", bg="#1e293b")
        lbl_card_sec1.pack(side="left", anchor="w")

        lbl_verified = tk.Label(card_sec1_top, text="✓ Channel Home Verified", font=("Segoe UI", 7, "bold"), fg="#10b981", bg="#1e293b")
        lbl_verified.pack(side="right", anchor="e")

        creator_flex_frame = tk.Frame(creator_card, bg="#1e293b")
        creator_flex_frame.pack(fill="x", pady=(2, 0))

        # Avatar Label Left
        self.avatar_label = tk.Label(creator_flex_frame, bg="#1e293b")
        self.avatar_label.pack(side="left", anchor="n", padx=(0, 10))

        creator_text_frame = tk.Frame(creator_flex_frame, bg="#1e293b")
        creator_text_frame.pack(side="left", fill="x", expand=True)

        self.label_creator_name = tk.Label(creator_text_frame, text="Loading Creator...", font=("Segoe UI", 13, "bold"), fg="#f8fafc", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.label_creator_name.pack(anchor="w")

        self.label_handle = tk.Label(creator_text_frame, text="@creator", font=("Segoe UI", 10), fg="#94a3b8", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.label_handle.pack(anchor="w", pady=(1, 3))

        self.label_sub_count = tk.Label(creator_text_frame, text="Subscriber count unavailable", font=("Segoe UI", 8), fg="#cbd5e1", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.label_sub_count.pack(anchor="w", pady=(0, 3))

        self.label_category = tk.Label(creator_text_frame, text="YouTube Creator Outreach", font=("Segoe UI", 8, "bold"), fg="#8b5cf6", bg="#1e293b")
        self.label_category.pack(anchor="w", pady=(0, 2))

        self.label_description = tk.Label(creator_text_frame, text="", font=("Segoe UI", 8), fg="#94a3b8", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.label_description.pack(anchor="w")

        # ----------------------------------------------------
        # 3. ORIGINAL VIDEO THUMBNAIL CARD
        # ----------------------------------------------------
        thumb_card = tk.Frame(scroll_frame, bg="#1e293b", highlightbackground="#334155", highlightthickness=1, padx=12, pady=10)
        thumb_card.pack(fill="x", pady=(0, 10))

        thumb_header_frame = tk.Frame(thumb_card, bg="#1e293b")
        thumb_header_frame.pack(fill="x", pady=(0, 6))

        lbl_thumb_title = tk.Label(thumb_header_frame, text="ORIGINAL VIDEO THUMBNAIL", font=("Segoe UI", 8, "bold"), fg="#cbd5e1", bg="#1e293b")
        lbl_thumb_title.pack(side="left", anchor="w")

        lbl_thumb_sub = tk.Label(thumb_header_frame, text="SELECTED VIDEO", font=("Segoe UI", 7, "bold"), fg="#ffffff", bg="#8b5cf6", padx=6, pady=2)
        lbl_thumb_sub.pack(side="right", anchor="e")

        self.lbl_video_title = tk.Label(thumb_card, text="Original selected video", font=("Segoe UI", 8), fg="#94a3b8", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.lbl_video_title.pack(anchor="w", pady=(0, 6))

        self.thumbnail_label = tk.Label(thumb_card, bg="#0f172a", text="[ Original Video Thumbnail ]", fg="#94a3b8", font=("Segoe UI", 9), pady=16)
        self.thumbnail_label.pack(fill="x")

        # ----------------------------------------------------
        # 4. EMAIL INFORMATION CARD
        # ----------------------------------------------------
        email_card = tk.Frame(scroll_frame, bg="#1e293b", highlightbackground="#334155", highlightthickness=1, padx=12, pady=10, cursor="xterm")
        email_card.pack(fill="x", pady=(0, 10))

        lbl_email_title = tk.Label(email_card, text="EMAIL INFORMATION", font=("Segoe UI", 8, "bold"), fg="#cbd5e1", bg="#1e293b", cursor="xterm")
        lbl_email_title.pack(anchor="w", pady=(0, 4))

        lbl_email_helper = tk.Label(email_card, text="Public Business Email Address:", font=("Segoe UI", 8), fg="#94a3b8", bg="#1e293b", cursor="xterm")
        lbl_email_helper.pack(anchor="w", pady=(0, 4))

        self.entry_email = tk.Entry(
            email_card,
            font=("Segoe UI", 10),
            bg="#0f172a",
            fg="#64748b",
            insertbackground="#ffffff",
            insertwidth=2,
            insertofftime=300,
            insertontime=600,
            highlightbackground="#334155",
            highlightcolor="#8b5cf6",
            highlightthickness=1,
            bd=0,
            relief="flat",
            takefocus=True,
        )
        self.entry_email.pack(fill="x", ipady=6, pady=(0, 6))

        lbl_src_title = tk.Label(email_card, text="Source:", font=("Segoe UI", 8, "bold"), fg="#cbd5e1", bg="#1e293b")
        lbl_src_title.pack(anchor="w", pady=(2, 2))

        self.source_var = tk.StringVar(value="YouTube Channel About")
        self.source_combo = ttk.Combobox(
            email_card,
            textvariable=self.source_var,
            values=["YouTube Channel About", "Instagram", "Website Contact", "Twitter", "Other"],
            state="readonly",
            font=("Segoe UI", 9),
        )
        self.source_combo.pack(fill="x", pady=(0, 6))

        # Direct card click delegation to entry
        email_card.bind("<Button-1>", lambda e: self._on_card_click())
        lbl_email_title.bind("<Button-1>", lambda e: self._on_card_click())
        lbl_email_helper.bind("<Button-1>", lambda e: self._on_card_click())

        # Email entry comprehensive interaction bindings
        self.entry_email.bind("<Button-1>", self._on_entry_click)
        self.entry_email.bind("<FocusIn>", self._on_entry_focus_in)
        self.entry_email.bind("<FocusOut>", self._on_entry_focus_out)
        self.entry_email.bind("<KeyPress>", self._on_entry_key_press)
        self.entry_email.bind("<KeyRelease>", self._on_entry_key_release)
        self.entry_email.bind("<Control-a>", self._on_email_select_all)
        self.entry_email.bind("<Control-A>", self._on_email_select_all)
        self.entry_email.bind("<Control-v>", self._on_email_paste)
        self.entry_email.bind("<Control-V>", self._on_email_paste)
        self.entry_email.bind("<Shift-Insert>", self._on_email_paste)
        self.entry_email.bind("<Return>", lambda evt: self._handle_save_and_next())
        self.entry_email.bind("<KP_Enter>", lambda evt: self._handle_save_and_next())
        self.entry_email.bind("<Tab>", lambda e: (self.source_combo.focus_set() if hasattr(self, "source_combo") and self.source_combo else None, "break")[1])
        self.entry_email.bind("<Shift-Tab>", self._on_email_shift_tab)
        self.entry_email.bind("<ISO_Left_Tab>", self._on_email_shift_tab)

        self.source_combo.bind("<Tab>", lambda e: (self.btn_save.focus_set() if hasattr(self, "btn_save") and self.btn_save else None, "break")[1])
        self.source_combo.bind("<Shift-Tab>", lambda e: (self.entry_email.focus_set() if hasattr(self, "entry_email") and self.entry_email else None, "break")[1])
        self.source_combo.bind("<ISO_Left_Tab>", lambda e: (self.entry_email.focus_set() if hasattr(self, "entry_email") and self.entry_email else None, "break")[1])

        self.label_status = tk.Label(email_card, text="", font=("Segoe UI", 9), fg="#ef4444", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.label_status.pack(anchor="w")

        # ----------------------------------------------------
        # 5. ACTION BUTTONS (SAVE, REJECT, SKIP, REOPEN)
        # ----------------------------------------------------
        self.btn_save = tk.Button(
            scroll_frame,
            text="✓  SAVE & NEXT",
            font=("Segoe UI", 11, "bold"),
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            pady=9,
            cursor="hand2",
            takefocus=True,
            command=self._handle_save_and_next,
        )
        self.btn_save.pack(fill="x", pady=(0, 6))
        self.btn_save.bind("<Tab>", lambda e: (self.btn_reject.focus_set() if hasattr(self, "btn_reject") and self.btn_reject else None, "break")[1])
        self.btn_save.bind("<Shift-Tab>", lambda e: (self.source_combo.focus_set() if hasattr(self, "source_combo") and self.source_combo else (self.entry_email.focus_set() if hasattr(self, "entry_email") and self.entry_email else None), "break")[1])
        self.btn_save.bind("<ISO_Left_Tab>", lambda e: (self.source_combo.focus_set() if hasattr(self, "source_combo") and self.source_combo else (self.entry_email.focus_set() if hasattr(self, "entry_email") and self.entry_email else None), "break")[1])

        self.btn_reject = tk.Button(
            scroll_frame,
            text="✕  REJECT / NO PUBLIC EMAIL",
            font=("Segoe UI", 11, "bold"),
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            pady=9,
            cursor="hand2",
            takefocus=True,
            command=self._handle_reject_and_next,
        )
        self.btn_reject.pack(fill="x", pady=(0, 6))
        self.btn_reject.bind("<Tab>", lambda e: (self.btn_skip.focus_set() if hasattr(self, "btn_skip") and self.btn_skip else None, "break")[1])
        self.btn_reject.bind("<Shift-Tab>", lambda e: (self.btn_save.focus_set() if hasattr(self, "btn_save") and self.btn_save else None, "break")[1])
        self.btn_reject.bind("<ISO_Left_Tab>", lambda e: (self.btn_save.focus_set() if hasattr(self, "btn_save") and self.btn_save else None, "break")[1])

        self.btn_skip = tk.Button(
            scroll_frame,
            text="⏭  SKIP CREATOR",
            font=("Segoe UI", 10, "bold"),
            bg="#334155",
            fg="#f8fafc",
            activebackground="#475569",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            pady=8,
            cursor="hand2",
            takefocus=True,
            command=self._handle_skip_and_next,
        )
        self.btn_skip.pack(fill="x", pady=(0, 6))
        self.btn_skip.bind("<Tab>", lambda e: (self.btn_reopen.focus_set() if hasattr(self, "btn_reopen") and self.btn_reopen else None, "break")[1])
        self.btn_skip.bind("<Shift-Tab>", lambda e: (self.btn_reject.focus_set() if hasattr(self, "btn_reject") and self.btn_reject else None, "break")[1])
        self.btn_skip.bind("<ISO_Left_Tab>", lambda e: (self.btn_reject.focus_set() if hasattr(self, "btn_reject") and self.btn_reject else None, "break")[1])

        # ----------------------------------------------------
        # 6. SECONDARY ACTION BROWSER BUTTON
        # ----------------------------------------------------
        self.btn_reopen = tk.Button(
            scroll_frame,
            text="⟳  REOPEN BROWSER",
            font=("Segoe UI", 10, "bold"),
            bg="#1e293b",
            fg="#94a3b8",
            activebackground="#334155",
            activeforeground="#ffffff",
            highlightbackground="#334155",
            highlightthickness=1,
            relief="flat",
            bd=0,
            pady=8,
            cursor="hand2",
            takefocus=True,
            command=self._handle_reopen_browser,
        )
        self.btn_reopen.pack(fill="x", pady=(0, 10))
        self.btn_reopen.bind("<Tab>", lambda e: (self.entry_url.focus_set() if hasattr(self, "entry_url") and self.entry_url else None, "break")[1])
        self.btn_reopen.bind("<Shift-Tab>", lambda e: (self.btn_skip.focus_set() if hasattr(self, "btn_skip") and self.btn_skip else None, "break")[1])
        self.btn_reopen.bind("<ISO_Left_Tab>", lambda e: (self.btn_skip.focus_set() if hasattr(self, "btn_skip") and self.btn_skip else None, "break")[1])

        # ----------------------------------------------------
        # 7. FOOTER
        # ----------------------------------------------------
        lbl_footer = tk.Label(scroll_frame, text="AI THUMBNAIL STUDIO   v1.0", font=("Segoe UI", 8), fg="#475569", bg="#0f172a")
        lbl_footer.pack(anchor="center", pady=(0, 6))

        # Render initial state & right Creator Outreach panel immediately
        self._update_ui_state(item, summary)
        log_perf("creator_panel_rendered")
        log_perf("thumbnail_rendered", video_id=getattr(item, "video_id", ""))

        # Realize main window shell on screen so UI shell becomes visible instantly (T+10-20ms)
        self.root.update_idletasks()
        self.root.update()
        log_perf("workspace_shell_visible", width=full_w, height=full_h)

        # Start UI thread heartbeat monitor to log any main thread blocking >200ms
        self._start_ui_heartbeat()

        # AFTER workspace_shell_visible is logged, submit background browser launch worker
        log_perf("browser_worker_submitted")
        try:
            self.browser_surface_frame.update_idletasks()
            self.root.update_idletasks()
        except Exception:
            pass
        surf_hwnd = self.browser_surface_frame.winfo_id()
        self.service.open_current_creator_browser_async(parent_hwnd=surf_hwnd, on_ready_callback=_on_browser_ready_callback)

        self.root.protocol("WM_DELETE_WINDOW", self.close_workspace_and_shutdown)
        try:
            self.root.mainloop()
        finally:
            self.close_workspace_and_shutdown()
            import gc
            gc.collect()

    def close_workspace_and_shutdown(self) -> None:
        """
        Initiates clean main-thread workspace closure and Playwright browser shutdown.
        Can be invoked by WM_DELETE_WINDOW or automatically upon queue completion.
        Idempotent: guarded by self._is_closing.
        """
        if getattr(self, "_is_closing", False):
            return
        self._is_closing = True
        log_perf("workspace_close_requested")
        logger.info("[GUI] Closing AI Thumbnail Studio Creator Outreach Workspace window...")

        # Hide/destroy Tkinter workspace shell cleanly on main thread
        try:
            # 1. Unset/unlink Tkinter variables while root is still alive
            if hasattr(self, "lbl_url_var") and self.lbl_url_var is not None:
                self.lbl_url_var = None
            if hasattr(self, "source_var") and self.source_var is not None:
                self.source_var = None

            # 2. Clear Tkinter PhotoImage references
            self.logo_img_tk = None
            self.avatar_img_tk = None
            self.thumb_img_tk = None
            self.thumbnail_img_tk = None

            # 3. Clear widget handles
            self.entry_email = None
            self.entry_url = None
            self.source_combo = None
            self.entry_notes = None
            self.label_creator_counter = None
            self.label_creator_name = None
            self.label_handle = None
            self.label_sub_count = None
            self.label_category = None
            self.label_description = None
            self.label_status = None
            self.label_summary = None
            self.progress_canvas = None
            self.thumbnail_label = None
            self.avatar_label = None
            self.lbl_video_title = None
            self.btn_skip = None
            self.btn_back = None
            self.btn_forward = None
            self.btn_reload = None
            self.toolbar_frame = None
            self.left_browser_container = None
            self.right_control_container = None
            self.browser_surface_frame = None
            self.browser_placeholder_label = None

            # 4. Withdraw, quit event loop, and destroy root
            if getattr(self, "root", None):
                r = self.root
                self.root = None
                try:
                    r.withdraw()
                except Exception:
                    pass
                try:
                    r.quit()
                except Exception:
                    pass
                try:
                    r.destroy()
                except Exception:
                    pass
        except Exception as exc:
            logger.debug(f"[GUI] Non-fatal error destroying root: {exc}")

        log_perf("workspace_hidden")

        # Perform browser cleanup asynchronously on background thread
        def _async_browser_shutdown():
            try:
                if self.service and self.service.browser_launcher:
                    self.service.browser_launcher.close_browser()
            except Exception as exc:
                logger.debug(f"[GUI] Non-fatal error in async browser close: {exc}")

        import threading
        threading.Thread(target=_async_browser_shutdown, daemon=True, name="async_browser_shutdown").start()

    def _start_ui_heartbeat(self) -> None:
        """Starts UI thread heartbeat monitor to detect any main-thread blocking >200ms."""
        self._last_heartbeat_time = time.perf_counter()

        def _heartbeat():
            if not getattr(self, "root", None):
                return
            now = time.perf_counter()
            delta_ms = (now - self._last_heartbeat_time) * 1000.0
            self._last_heartbeat_time = now
            if delta_ms > 200.0:
                logger.warning(f"[UI_FREEZE_DETECTED] Tkinter main thread blocked for {delta_ms:.2f}ms! (Target <50ms)")
            else:
                logger.debug(f"[UI_HEARTBEAT] delta_ms={delta_ms:.2f}ms")
            try:
                self.root.after(50, _heartbeat)
            except Exception:
                pass

        try:
            self.root.after(50, _heartbeat)
        except Exception:
            pass

    def _execute_address_bar_navigation(self, url: str) -> None:
        """Executes address bar URL navigation asynchronously on background worker."""
        if not self.service:
            return

        self._set_ui_busy(True)
        self.lbl_url_var.set(url)

        def _bg_nav():
            code = "SUCCESS"
            msg = f"Navigated to {url}"
            try:
                ok = self.service.navigate_to_url_async(url)
                if not ok:
                    code = "ERROR"
                    msg = f"Failed to navigate to {url}"
            except Exception as exc:
                code = "ERROR"
                msg = str(exc)

            curr_url = self.service.get_current_url()
            if getattr(self, "root", None):
                self.root.after(0, lambda: self._on_address_bar_nav_complete(code, msg, curr_url))

        import threading
        threading.Thread(target=_bg_nav, daemon=True, name="bg_address_bar_nav").start()

    def _on_address_bar_nav_complete(self, code: str, msg: str, final_url: str) -> None:
        self._set_ui_busy(False)
        self.lbl_url_var.set(final_url)
        self._sync_browser_toolbar_state()

    def _on_nav_back_click(self) -> None:
        def _bg():
            if self.service and self.service.browser_launcher:
                self.service.browser_launcher.go_back()
                self._sync_browser_toolbar_state()
        import threading
        threading.Thread(target=_bg, daemon=True).start()

    def _on_nav_forward_click(self) -> None:
        def _bg():
            if self.service and self.service.browser_launcher:
                self.service.browser_launcher.go_forward()
                self._sync_browser_toolbar_state()
        import threading
        threading.Thread(target=_bg, daemon=True).start()

    def _on_nav_reload_click(self) -> None:
        def _bg():
            if self.service and self.service.browser_launcher:
                self.service.browser_launcher.reload_page()
                self._sync_browser_toolbar_state()
        import threading
        threading.Thread(target=_bg, daemon=True).start()

    def _sync_browser_toolbar_state(self) -> None:
        if not getattr(self, "root", None) or getattr(self, "_is_closing", False):
            return
        try:
            if self.service:
                curr_url = self.service.get_current_url()
                if curr_url and hasattr(self, "lbl_url_var") and self.lbl_url_var:
                    if self.root.focus_get() != self.entry_url:
                        self.root.after(0, lambda u=curr_url: self.lbl_url_var.set(u))
        except Exception as exc:
            logger.debug(f"[GUI] Sync toolbar state error: {exc}")

    def _log_email_state(self, trigger_event: str) -> None:
        """Logs comprehensive focus/state diagnostic snapshot under [TAI][EMAIL][STATE]."""
        if not getattr(self, "entry_email", None):
            return
        try:
            from datetime import datetime
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            creator_name = "None"
            if self.service and getattr(self.service, "current_item", None):
                creator_name = str(getattr(self.service.current_item, "channel_name", "None"))

            widget_state = "unknown"
            if getattr(self, "entry_email", None):
                try:
                    if hasattr(self.entry_email, "winfo_exists") and not self.entry_email.winfo_exists():
                        widget_state = "destroyed"
                    else:
                        widget_state = str(self.entry_email.cget("state"))
                except Exception:
                    pass

            focused_w_name = "None"
            has_foc = False
            if getattr(self, "root", None):
                try:
                    if hasattr(self.root, "winfo_exists") and self.root.winfo_exists():
                        focused_w = self.root.focus_get()
                        focused_w_name = str(focused_w) if focused_w is not None else "None"
                        has_foc = bool(focused_w == self.entry_email)
                except Exception:
                    pass

            val_len = 0
            if getattr(self, "entry_email", None):
                try:
                    if hasattr(self.entry_email, "winfo_exists") and not self.entry_email.winfo_exists():
                        val_len = 0
                    else:
                        val_len = len(str(self.entry_email.get()))
                except Exception:
                    val_len = 0

            bindtags_str = ""
            if getattr(self, "entry_email", None):
                try:
                    if hasattr(self.entry_email, "winfo_exists") and not self.entry_email.winfo_exists():
                        bindtags_str = ""
                    elif hasattr(self.entry_email, "bindtags"):
                        bindtags_list = [str(b) for b in self.entry_email.bindtags()]
                        bindtags_str = ", ".join(bindtags_list)
                except Exception:
                    pass

            native_foc_hwnd = 0
            fore_hwnd = 0
            if sys.platform == "win32" and not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    import ctypes
                    user32 = ctypes.windll.user32
                    f_h = user32.GetForegroundWindow()
                    fore_hwnd = int(f_h) if f_h else 0
                    n_h = user32.GetFocus()
                    native_foc_hwnd = int(n_h) if n_h else 0
                except Exception:
                    pass

            logger.info(
                f"[TAI][EMAIL][STATE] trigger={trigger_event} timestamp={ts} creator={repr(creator_name)} "
                f"widget_state={widget_state} has_focus={has_foc} focus_get={focused_w_name} "
                f"has_placeholder={self._has_placeholder} val_len={val_len} "
                f"bindtags=[{bindtags_str}] fore_hwnd={fore_hwnd} native_focus_hwnd={native_foc_hwnd}"
            )
        except Exception as exc:
            logger.debug(f"[TAI][EMAIL][STATE] Logging error: {exc}")

    def _claim_window_focus(self, target_widget=None) -> None:
        """Reclaims native OS keyboard focus to the Tkinter workspace window and routes focus to target_widget."""
        if not getattr(self, "root", None):
            return
        if sys.platform == "win32":
            try:
                if self.root.winfo_exists() and self.root.winfo_viewable():
                    import ctypes
                    from ctypes import wintypes
                    user32 = ctypes.windll.user32
                    kernel32 = ctypes.windll.kernel32

                    root_hwnd = self.root.winfo_id()
                    top_hwnd = user32.GetAncestor(root_hwnd, 2) or root_hwnd
                    curr_tid = kernel32.GetCurrentThreadId()

                    fore_hwnd = user32.GetForegroundWindow()
                    chrome_hwnd = None
                    if self.service and getattr(self.service, "browser_launcher", None):
                        chrome_hwnd = getattr(self.service.browser_launcher, "embedded_chrome_hwnd", None)

                    # Determine foreign threads holding foreground or embedded browser focus
                    attached_tids = []
                    for h in (fore_hwnd, chrome_hwnd):
                        if h and user32.IsWindow(h):
                            tid = wintypes.DWORD()
                            user32.GetWindowThreadProcessId(h, ctypes.byref(tid))
                            if tid.value and tid.value != curr_tid and tid.value not in attached_tids:
                                if user32.AttachThreadInput(curr_tid, tid.value, True):
                                    attached_tids.append(tid.value)

                    try:
                        user32.BringWindowToTop(top_hwnd)
                        user32.SetForegroundWindow(top_hwnd)
                        user32.SetFocus(root_hwnd)
                    finally:
                        for tid_val in attached_tids:
                            user32.AttachThreadInput(curr_tid, tid_val, False)
            except Exception as exc:
                logger.debug(f"[CLAIM_FOCUS] Win32 focus claim error: {exc}")
        try:
            if target_widget and hasattr(target_widget, "focus_force"):
                target_widget.focus_force()
            elif hasattr(self, "entry_email") and self.entry_email:
                self.entry_email.focus_force()
        except Exception:
            pass
        self._log_email_state("claim_window_focus")

    def _clear_placeholder(self) -> None:
        if not self.entry_email:
            return
        raw = self.entry_email.get()
        if self._has_placeholder or raw == self._placeholder_text:
            self.entry_email.delete(0, "end")
            self.entry_email.config(fg="#f8fafc")
            self._has_placeholder = False
            self._log_email_state("clear_placeholder")

    def _set_placeholder(self) -> None:
        if self.entry_email:
            self.entry_email.delete(0, "end")
            self.entry_email.insert(0, self._placeholder_text)
            self.entry_email.config(
                fg="#64748b",
                highlightbackground="#334155",
                highlightcolor="#8b5cf6",
                highlightthickness=1,
            )
            self._has_placeholder = True
            self._log_email_state("set_placeholder")

    def _clear_error_state(self) -> None:
        """Clears any active validation error message and restores the email input highlight to active focused state."""
        if hasattr(self, "label_status") and self.label_status:
            curr_fg = self.label_status.cget("fg")
            curr_text = self.label_status.cget("text")
            if curr_fg == "#ef4444" or (curr_text and ("valid email" in curr_text.lower() or "error" in curr_text.lower())):
                self.label_status.config(text="")
        if self.entry_email:
            self.entry_email.config(
                highlightbackground="#8b5cf6",
                highlightcolor="#8b5cf6",
                highlightthickness=2,
            )

    def _on_entry_focus_in(self, event=None) -> None:
        self._clear_placeholder()
        self._clear_error_state()
        if self.entry_email:
            self.entry_email.config(
                highlightbackground="#8b5cf6",
                highlightcolor="#8b5cf6",
                highlightthickness=2,
                insertbackground="#ffffff",
                insertwidth=2,
                fg="#f8fafc",
            )
        self._log_email_state("focus_in")

    def _on_entry_focus_out(self, event=None) -> None:
        if not self.entry_email:
            return
        val = self.entry_email.get().strip()
        if not val or val == self._placeholder_text:
            self._set_placeholder()
        else:
            self.entry_email.config(
                highlightbackground="#334155",
                highlightthickness=1,
                fg="#f8fafc",
            )
            self._has_placeholder = False
        self._log_email_state("focus_out")

    def _on_card_click(self, event=None):
        self._claim_window_focus(self.entry_email)
        if not self.entry_email:
            return None
        self.entry_email.focus_force()
        self._clear_error_state()
        if self._has_placeholder or self.entry_email.get() == self._placeholder_text:
            self._clear_placeholder()
            self.entry_email.icursor(0)
        else:
            self.entry_email.icursor(tk.END)
        self.entry_email.config(
            highlightbackground="#8b5cf6",
            highlightcolor="#8b5cf6",
            highlightthickness=2,
            insertbackground="#ffffff",
            insertwidth=2,
            fg="#f8fafc",
        )
        self._log_email_state("card_click")
        return "break"

    def _on_entry_click(self, event=None):
        self._claim_window_focus(self.entry_email)
        if not self.entry_email:
            return None
        self.entry_email.focus_force()
        self._clear_error_state()
        if self._has_placeholder or self.entry_email.get() == self._placeholder_text:
            self._clear_placeholder()
            self.entry_email.icursor(0)
        self.entry_email.config(
            highlightbackground="#8b5cf6",
            highlightcolor="#8b5cf6",
            highlightthickness=2,
            insertbackground="#ffffff",
            insertwidth=2,
            fg="#f8fafc",
        )
        self._log_email_state("entry_click")
        return None  # Crucial: DO NOT return 'break' so Tkinter's native Entry Button-1 handler executes

    def _on_entry_key_press(self, event):
        if self._has_placeholder or (self.entry_email and self.entry_email.get() == self._placeholder_text):
            if event.keysym not in ("Tab", "ISO_Left_Tab", "Return", "KP_Enter", "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Caps_Lock"):
                self._clear_placeholder()

        self._clear_error_state()
        if self.entry_email:
            self.entry_email.config(fg="#f8fafc")

        logger.debug(
            f"[TAI][EMAIL][KEY] key={repr(event.char)} keysym={event.keysym} "
            f"has_placeholder={self._has_placeholder} "
            f"val_len={len(self.entry_email.get()) if self.entry_email else 0}"
        )
        self._log_email_state(f"key_press:{event.keysym}")
        return None  # Crucial: ALWAYS return None for printable keys so native Entry insertion runs!

    def _on_entry_key_release(self, event):
        if not self.entry_email:
            return None
        val = self.entry_email.get()
        if val and val != self._placeholder_text:
            self._has_placeholder = False
            self.entry_email.config(fg="#f8fafc")

        self._clear_error_state()
        self._log_email_state(f"key_release:{event.keysym}")
        return None

    def _on_email_select_all(self, event=None):
        if self.entry_email and self.entry_email.cget("state") == "normal":
            if not self._has_placeholder and self.entry_email.get() != self._placeholder_text:
                self.entry_email.selection_range(0, tk.END)
                self.entry_email.icursor(tk.END)
        return "break"

    def _on_email_paste(self, event=None):
        try:
            clip = self.root.clipboard_get()
            if clip and self.entry_email:
                clean_clip = clip.strip()
                self._clear_placeholder()
                if self.entry_email.selection_present():
                    self.entry_email.delete(tk.SEL_FIRST, tk.SEL_LAST)
                self.entry_email.insert(tk.INSERT, clean_clip)
                self.entry_email.config(fg="#f8fafc")
                self._has_placeholder = False
                self._clear_error_state()
            return "break"
        except Exception:
            return "break"

    def _on_email_tab(self, event=None):
        if hasattr(self, "btn_save") and self.btn_save:
            self.btn_save.focus_set()
        return "break"

    def _on_email_shift_tab(self, event=None):
        if hasattr(self, "entry_url") and self.entry_url:
            self.entry_url.focus_set()
        return "break"

    def _update_ui_state(self, item: Optional[Any], summary: Any) -> None:
        if self.label_summary:
            self.label_summary.config(
                text=f"FOUND {summary.completed}   |   REJECTED {summary.rejected}   |   REMAINING {summary.remaining}"
            )

        total_proc = summary.completed + summary.rejected
        pct = (total_proc / summary.total) if summary.total > 0 else 1.0

        if self.progress_canvas:
            self.root.update_idletasks()
            cw = self.progress_canvas.winfo_width() or 200
            ch = self.progress_canvas.winfo_height() or 5
            self.progress_canvas.delete("all")
            self.progress_canvas.create_rectangle(0, 0, cw, ch, fill="#334155", width=0)
            self.progress_canvas.create_rectangle(0, 0, int(cw * pct), ch, fill="#8b5cf6", width=0)

        if item is None or (summary and getattr(summary, "remaining", 1) == 0):
            self._current_displayed_video_id = ""
            total_n = getattr(summary, "total", 0)
            comp_n = getattr(summary, "completed", 0)
            if self.label_creator_counter:
                self.label_creator_counter.config(text=f"Creator {comp_n} / {total_n}")
            if self.label_creator_name:
                self.label_creator_name.config(text="🎉 CREATOR OUTREACH COMPLETE!")
            if self.label_handle:
                self.label_handle.config(text="All candidate creators processed successfully.")
            if self.entry_email:
                self.entry_email.config(state="disabled")
            if self.label_status:
                self.label_status.config(text="All emails saved or rejected.", fg="#22c55e")

            # Queue remaining is 0! Schedule asynchronous workspace close & browser shutdown
            logger.info("[GUI] Queue remaining is 0. All creators completed! Initiating workspace closure...")
            self.close_workspace_and_shutdown()
            return

        is_new_creator = (getattr(self, "_current_displayed_video_id", "") != getattr(item, "video_id", ""))
        self._current_displayed_video_id = getattr(item, "video_id", "")

        idx = summary.completed + summary.rejected + 1
        if self.label_creator_counter:
            self.label_creator_counter.config(text=f"Creator {idx} / {summary.total}")

        if self.label_creator_name:
            c_name = item.channel_name
            if not c_name or c_name == "YouTube Creator":
                c_name = "Channel name unavailable"
            self.label_creator_name.config(text=c_name)

        c_url = item.channel_url or item.video_url
        handle = getattr(item, "handle", "")
        if not handle and "@" in c_url:
            handle = "@" + c_url.split("@")[-1].split("/")[0]
        elif not handle:
            handle = f"@{re.sub(r'[^a-zA-Z0-9_]', '', (item.channel_name or '')).lower()}"

        if self.label_handle:
            self.label_handle.config(text=handle)

        subs_raw = getattr(item, "subscribers", "").strip()
        vids_raw = getattr(item, "videos_count", "").strip()

        if not subs_raw or subs_raw == "Channel Home Verified" or "unavailable" in subs_raw.lower():
            clean_subs = ""
        else:
            clean_sub_num = re.sub(r"\s*subscribers?", "", subs_raw, flags=re.IGNORECASE).strip()
            clean_subs = f"{clean_sub_num} subscribers" if clean_sub_num else ""

        if vids_raw:
            clean_vid_num = re.sub(r"\s*videos?", "", vids_raw, flags=re.IGNORECASE).strip()
            clean_vids = f"{clean_vid_num} videos" if clean_vid_num else ""
        else:
            clean_vids = ""

        if clean_subs and clean_vids:
            meta_text = f"{clean_subs}  •  {clean_vids}"
        elif clean_subs:
            meta_text = clean_subs
        elif clean_vids:
            meta_text = f"Subscriber count unavailable  •  {clean_vids}"
        else:
            meta_text = "Subscriber count unavailable"

        if self.label_sub_count:
            self.label_sub_count.config(text=meta_text)

        cat_text = getattr(item, "category", "") or "YouTube Creator Outreach"
        if self.label_category:
            self.label_category.config(text=f"🔥 {cat_text}" if "Natural" in cat_text else cat_text)

        desc_text = getattr(item, "description", "")
        if self.label_description:
            self.label_description.config(text=desc_text if desc_text else "")

        # Render Channel Avatar
        if self.avatar_label:
            av_tk = load_channel_avatar(handle, getattr(item, "avatar_url", ""), target_size=54)
            if av_tk:
                self.avatar_img_tk = av_tk
                self.avatar_label.config(image=self.avatar_img_tk, text="", bg="#1e293b")

        if self.entry_email:
            self.entry_email.config(state="normal")
            if is_new_creator:
                self.entry_email.config(
                    highlightbackground="#334155",
                    highlightcolor="#8b5cf6",
                    highlightthickness=1,
                )
                self.entry_email.delete(0, "end")
                existing_email = getattr(item, "email", "") or getattr(item, "contact_email", "") or ""
                if existing_email and existing_email.strip():
                    self.entry_email.insert(0, existing_email.strip())
                    self.entry_email.config(fg="#f8fafc")
                    self._has_placeholder = False
                else:
                    self._set_placeholder()

        if is_new_creator and self.label_status:
            self.label_status.config(text="")

        if hasattr(self, "lbl_video_title") and self.lbl_video_title:
            v_title = getattr(item, "title", "")
            if not v_title or v_title.startswith("Video "):
                v_title = f"Selected Video: {item.video_id}"
            self.lbl_video_title.config(text=v_title)

        if hasattr(self, "source_var") and self.source_var:
            src_val = getattr(item, "manual_source", "") or "YouTube Channel About"
            self.source_var.set(src_val)

        notes_val = getattr(item, "manual_evidence", "")
        if not notes_val and getattr(item, "alternate_routes", None):
            routes = item.alternate_routes
            if isinstance(routes, dict) and routes:
                hints = [f"{k}: {v}" for k, v in routes.items()]
                notes_val = " | ".join(hints)
        self._internal_evidence = notes_val
        if hasattr(self, "entry_notes") and self.entry_notes:
            self.entry_notes.delete(0, "end")
            if notes_val:
                self.entry_notes.insert(0, notes_val)

        if self.thumbnail_label:
            target_w = 320
            if hasattr(self, "right_control_container") and self.right_control_container:
                w_curr = self.right_control_container.winfo_width()
                if w_curr > 100:
                    target_w = max(200, min(380, w_curr - 32))
            elif self.thumbnail_label.winfo_width() > 100:
                target_w = max(200, min(380, self.thumbnail_label.winfo_width() - 24))

            thumb_tk = load_creator_thumbnail(item.video_id, getattr(item, "thumbnail_url", ""), target_width=target_w)
            if thumb_tk:
                self.thumb_img_tk = thumb_tk
                self.thumbnail_label.config(image=self.thumb_img_tk, text="", bg="#1e293b", pady=0)
            else:
                self.thumbnail_label.config(
                    image="",
                    text=f"[ Original Video Thumbnail: {item.video_id} ]",
                    fg="#94a3b8",
                    bg="#0f172a",
                    pady=16,
                )

        self._log_email_state(f"update_ui_state:{'new_creator' if is_new_creator else 'metadata_refresh'}")

    def _set_ui_busy(self, is_busy: bool, status_msg: str = "") -> None:
        """Updates UI busy state and enables/disables action controls."""
        self._is_busy = is_busy
        state_str = "disabled" if is_busy else "normal"

        if hasattr(self, "btn_save") and self.btn_save:
            try:
                self.btn_save.config(state=state_str)
            except Exception:
                pass

        if hasattr(self, "btn_reject") and self.btn_reject:
            try:
                self.btn_reject.config(state=state_str)
            except Exception:
                pass

        if hasattr(self, "btn_skip") and self.btn_skip:
            try:
                self.btn_skip.config(state=state_str)
            except Exception:
                pass

        if hasattr(self, "label_status") and self.label_status and status_msg:
            try:
                self.label_status.config(text=status_msg, fg="#38bdf8" if is_busy else "#ef4444")
            except Exception:
                pass

    def _update_auth_status_ui(self) -> None:
        """Updates UI status indicators for Google/YouTube, Instagram, Facebook, X/Twitter session status."""
        try:
            from modules.email_research_queue.auth_manager import Module0BAuthManager
            prof_dir = self.service.browser_launcher.profile_dir if (self.service and getattr(self.service, "browser_launcher", None)) else None
            auth_mgr = Module0BAuthManager(profile_dir=prof_dir)
            status = auth_mgr.get_authentication_status()

            if hasattr(self, "lbl_auth_google") and self.lbl_auth_google:
                g_email = status["details"].get("google_email", "Authenticated")
                g_txt = f"✓ Google / YouTube: {g_email}" if status["google_youtube"] else "• Google / YouTube: Unauthenticated"
                self.lbl_auth_google.config(text=g_txt, fg="#22c55e" if status["google_youtube"] else "#94a3b8")

            if hasattr(self, "lbl_auth_ig") and self.lbl_auth_ig:
                ig_txt = "✓ Instagram: Authenticated" if status["instagram"] else "• Instagram: Unauthenticated"
                self.lbl_auth_ig.config(text=ig_txt, fg="#22c55e" if status["instagram"] else "#94a3b8")

            if hasattr(self, "lbl_auth_fb") and self.lbl_auth_fb:
                fb_txt = "✓ Facebook: Authenticated" if status["facebook"] else "• Facebook: Unauthenticated"
                self.lbl_auth_fb.config(text=fb_txt, fg="#22c55e" if status["facebook"] else "#94a3b8")

            if hasattr(self, "lbl_auth_x") and self.lbl_auth_x:
                x_txt = "✓ X / Twitter: Authenticated" if status["x_twitter"] else "• X / Twitter: Unauthenticated"
                self.lbl_auth_x.config(text=x_txt, fg="#22c55e" if status["x_twitter"] else "#94a3b8")

            if hasattr(self, "label_auth_status") and self.label_auth_status:
                self.label_auth_status.config(text=status["summary_text"], fg="#cbd5e1")
        except Exception as exc:
            logger.debug(f"[GUI] Non-fatal auth status UI update exception: {exc}")

    def _handle_open_login_chrome(self) -> None:
        """Handles user clicking OPEN LOGIN CHROME / AUTHENTICATION COMPLETE button."""
        from modules.email_research_queue.auth_manager import Module0BAuthManager
        prof_dir = self.service.browser_launcher.profile_dir if (self.service and getattr(self.service, "browser_launcher", None)) else None
        auth_mgr = Module0BAuthManager(profile_dir=prof_dir)

        if auth_mgr.is_auth_browser_running():
            logger.info("[GUI] User clicked AUTHENTICATION COMPLETE. Closing Real Chrome and releasing profile locks...")
            auth_mgr.stop_authentication_browser()
            auth_mgr.wait_for_auth_browser_exit(timeout_sec=10)
            self._update_auth_status_ui()
            if hasattr(self, "btn_open_login_chrome") and self.btn_open_login_chrome:
                self.btn_open_login_chrome.config(text="🚀 OPEN LOGIN CHROME", bg="#2563eb")
            if hasattr(self, "label_auth_status") and self.label_auth_status:
                self.label_auth_status.config(text="Authentication complete. Profile ready for research.", fg="#22c55e")
            return

        # Close active research browser first to release profile locks
        if self.service and getattr(self.service, "browser_launcher", None):
            try:
                self.service.browser_launcher.close_browser()
            except Exception as exc:
                logger.debug(f"[GUI] Pre-auth research browser close: {exc}")

        ok = auth_mgr.start_authentication_browser()
        if ok:
            if hasattr(self, "btn_open_login_chrome") and self.btn_open_login_chrome:
                self.btn_open_login_chrome.config(text="✓ AUTHENTICATION COMPLETE", bg="#16a34a")
            if hasattr(self, "label_auth_status") and self.label_auth_status:
                self.label_auth_status.config(
                    text="Real Chrome login window opened. Log into your accounts, then click 'AUTHENTICATION COMPLETE'.",
                    fg="#f59e0b",
                )
        else:
            if hasattr(self, "label_auth_status") and self.label_auth_status:
                self.label_auth_status.config(
                    text="Could not locate system Google Chrome executable. Please install Chrome.",
                    fg="#ef4444",
                )

    def _handle_open_setup_wizard(self) -> None:
        """Launches the Setup & Repair Wizard GUI dialog."""
        try:
            from modules.setup.wizard_ui import SetupWizardGUI
            wiz = SetupWizardGUI()
            wiz.launch()
        except Exception as exc:
            logger.error(f"[GUI] Error launching setup wizard: {exc}")

    def _handle_save_and_next(self) -> None:
        self._log_email_state("handle_save_and_next")
        if getattr(self, "_is_busy", False) or not self.entry_email:
            logger.debug("[GUI] Save & Next ignored: UI is currently busy")
            return

        raw_email = self.entry_email.get()
        if self._has_placeholder or raw_email.strip() == self._placeholder_text:
            raw_email = ""

        clean_email = raw_email.strip()
        source = self.source_var.get() if (hasattr(self, "source_var") and self.source_var) else "YouTube Channel About"
        notes = self.entry_notes.get() if (hasattr(self, "entry_notes") and self.entry_notes) else (getattr(self, "_internal_evidence", "") or "")

        from modules.email_research_queue.service import is_valid_email_syntax
        if not clean_email or not is_valid_email_syntax(clean_email):
            if self.label_status:
                self.label_status.config(text="Please enter a valid email address (Malformed email syntax. Must be in format user@domain.tld)", fg="#ef4444")
            if self.entry_email:
                self.entry_email.config(
                    highlightbackground="#ef4444",
                    highlightcolor="#ef4444",
                    highlightthickness=2,
                )
                self.entry_email.focus_set()
            return

        self._set_ui_busy(True, "Saving email...")
        t_start = time.perf_counter()

        def _bg_save_worker():
            try:
                code, msg, summary = self.service.validate_and_save_email(
                    clean_email,
                    source=source,
                    notes=notes,
                    force_duplicate=False,
                )

                if code == "DUPLICATE_WARNING":
                    def _prompt_dup():
                        import tkinter.messagebox as mb
                        proceed = mb.askyesno("Duplicate Email Warning", f"{msg}\n\nDo you want to use this email anyway?")
                        if proceed:
                            def _bg_force():
                                c2, m2, s2 = self.service.validate_and_save_email(
                                    clean_email,
                                    source=source,
                                    notes=notes,
                                    force_duplicate=True,
                                )
                                if self.root:
                                    self.root.after(0, lambda: self._on_action_complete(c2, m2, s2, t_start, "save"))
                            import threading
                            threading.Thread(target=_bg_force, daemon=True, name="bg_save_force_worker").start()
                        else:
                            self._set_ui_busy(False, "")
                    if self.root:
                        self.root.after(0, _prompt_dup)
                else:
                    if self.root and not getattr(self, "_is_closing", False):
                        try:
                            self.root.after(0, lambda: self._on_action_complete(code, msg, summary, t_start, "save"))
                        except Exception:
                            pass
            except Exception as exc:
                logger.error(f"[GUI] Error in background save worker: {exc}")
                if self.root and not getattr(self, "_is_closing", False):
                    try:
                        self.root.after(0, lambda: self._on_action_error(str(exc)))
                    except Exception:
                        pass

        import threading
        threading.Thread(target=_bg_save_worker, daemon=True, name="bg_save_worker").start()

    def _handle_reject_and_next(self) -> None:
        self._log_email_state("handle_reject_and_next")
        if getattr(self, "_is_busy", False):
            logger.debug("[GUI] Reject & Next ignored: UI is currently busy")
            return

        notes = self.entry_notes.get() if (hasattr(self, "entry_notes") and self.entry_notes) else (getattr(self, "_internal_evidence", "") or "")
        self._set_ui_busy(True, "Rejecting creator...")
        t_start = time.perf_counter()

        def _bg_reject_worker():
            try:
                code, msg, summary = self.service.reject_creator(notes=notes)
                if self.root and not getattr(self, "_is_closing", False):
                    try:
                        self.root.after(0, lambda: self._on_action_complete(code, msg, summary, t_start, "reject"))
                    except Exception:
                        pass
            except Exception as exc:
                logger.error(f"[GUI] Error in background reject worker: {exc}")
                if self.root and not getattr(self, "_is_closing", False):
                    try:
                        self.root.after(0, lambda: self._on_action_error(str(exc)))
                    except Exception:
                        pass

        import threading
        threading.Thread(target=_bg_reject_worker, daemon=True, name="bg_reject_worker").start()

    def _handle_skip_and_next(self) -> None:
        self._log_email_state("handle_skip_and_next")
        if getattr(self, "_is_busy", False):
            logger.debug("[GUI] Skip ignored: UI is currently busy")
            return

        self._set_ui_busy(True, "Skipping creator...")
        t_start = time.perf_counter()

        def _bg_skip_worker():
            try:
                code, msg, summary = self.service.skip_creator()
                if self.root and not getattr(self, "_is_closing", False):
                    try:
                        self.root.after(0, lambda: self._on_action_complete(code, msg, summary, t_start, "skip"))
                    except Exception:
                        pass
            except Exception as exc:
                logger.error(f"[GUI] Error in background skip worker: {exc}")
                if self.root and not getattr(self, "_is_closing", False):
                    try:
                        self.root.after(0, lambda: self._on_action_error(str(exc)))
                    except Exception:
                        pass

        import threading
        threading.Thread(target=_bg_skip_worker, daemon=True, name="bg_skip_worker").start()

    def _on_action_complete(self, code: str, msg: str, summary: Any, t_start: float, action_type: str) -> None:
        duration_ms = (time.perf_counter() - t_start) * 1000.0
        logger.info(f"[UI-BLOCK] event={action_type}_completed duration_ms={duration_ms:.2f}ms code={code}")
        self._set_ui_busy(False, "")

        if code == "SUCCESS":
            self._update_ui_state(self.service.current_item, summary)
            if self.service and self.service.browser_launcher:
                self._sync_browser_toolbar_state()
            self._claim_window_focus(self.entry_email)
        else:
            if self.label_status:
                self.label_status.config(text=msg, fg="#ef4444")
        self._log_email_state(f"action_complete:{action_type}:{code}")

    def _on_action_error(self, err_msg: str) -> None:
        self._set_ui_busy(False, "")
        if self.label_status:
            self.label_status.config(text=f"Action failed: {err_msg}", fg="#ef4444")

    def _handle_reopen_browser(self) -> None:
        if getattr(self, "_is_busy", False):
            return

        self._set_ui_busy(True, "Reopening browser...")

        def _bg_reopen():
            try:
                if self.service:
                    self.service.reopen_browser()
            except Exception as exc:
                logger.debug(f"[GUI] Error reopening browser: {exc}")
            finally:
                if self.root:
                    self.root.after(0, lambda: self._set_ui_busy(False, ""))

        import threading
        threading.Thread(target=_bg_reopen, daemon=True, name="bg_reopen_worker").start()


class EmailResearchControllerCLI:

    def __init__(self, service: EmailResearchQueueService) -> None:
        self.service = service

    def start(self) -> None:
        summary = self.service.initialize_queue()
        item, summary = self.service.start_next_creator()

        print("\n========================================")
        print("AI THUMBNAIL STUDIO — CREATOR OUTREACH WORKSPACE (CLI MODE)")
        print("========================================")

        while item is not None:
            idx = summary.completed + summary.rejected + 1
            print(f"\n[Creator {idx} / {summary.total}]")
            print(f"Name:    {item.channel_name}")
            print(f"Handle:  {item.handle}")
            print(f"Channel: {item.channel_url}")
            print(f"Status:  Found={summary.completed} | Rejected={summary.rejected} | Remaining={summary.remaining}")
            print("----------------------------------------")
            print("Commands:")
            print("  <email@address.com>  → Save email & advance to next creator")
            print("  r / reject           → Reject creator & remove from creators.csv")
            print("  q / quit             → Quit controller\n")

            try:
                user_in = input("Enter email or command > ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\n[!] Exiting Email Research Queue.")
                break

            if not user_in:
                continue

            if user_in.lower() in ("q", "quit", "exit"):
                print("[OK] Exiting research controller.")
                break

            if user_in.lower() in ("r", "reject", "reject & next"):
                code, msg, summary = self.service.reject_creator()
                print(f"[REJECT] {msg}")
                item = self.service.current_item
                continue

            code, msg, summary = self.service.validate_and_save_email(user_in, force_duplicate=False)
            if code == "DUPLICATE_WARNING":
                print(f"\n[WARNING] {msg}")
                try:
                    conf = input("Use this email anyway? (y/n) > ").strip().lower()
                except (KeyboardInterrupt, EOFError):
                    break
                if conf in ("y", "yes"):
                    code, msg, summary = self.service.validate_and_save_email(user_in, force_duplicate=True)

            if code == "SUCCESS":
                print(f"[SUCCESS] {msg}")
                item = self.service.current_item
            else:
                print(f"[ERROR] {msg}")

        tot_val = getattr(summary, "total", 0)
        comp_val = getattr(summary, "manually_verified", getattr(summary, "completed", 0))
        rej_val = getattr(summary, "no_public_email", getattr(summary, "rejected", 0))
        rem_val = getattr(summary, "remaining", 0)

        print("\n========================================")
        print("EMAIL RESEARCH COMPLETE")
        print(f"Total:     {tot_val}")
        print(f"Completed: {comp_val}")
        print(f"Rejected:  {rej_val}")
        print(f"Remaining: {rem_val}")
        print("========================================\n")
