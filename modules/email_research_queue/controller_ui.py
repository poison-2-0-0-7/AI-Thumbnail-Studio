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
import re
import sys
import time
import urllib.request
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
        Path("C:/Users/iafsa/Downloads/Ai Thumbnail Studio Logo.png"),
        Path("C:/Users/iafsa/Downloads/Ai Thumbnail Studio Logo(1).png"),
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

        self.logo_img_tk: Optional[Any] = None
        self.avatar_img_tk: Optional[Any] = None
        self.thumb_img_tk: Optional[Any] = None
        self._has_placeholder: bool = True
        self._placeholder_text: str = "Enter a public/business contact email..."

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
            if self.service and getattr(self.service, "browser_launcher", None):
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

        lbl_caption = tk.Label(thumb_card, text="Original selected video", font=("Segoe UI", 8), fg="#94a3b8", bg="#1e293b")
        lbl_caption.pack(anchor="w", pady=(0, 6))

        self.thumbnail_label = tk.Label(thumb_card, bg="#0f172a", text="[ Original Video Thumbnail ]", fg="#94a3b8", font=("Segoe UI", 9), pady=16)
        self.thumbnail_label.pack(fill="x")

        # ----------------------------------------------------
        # 4. EMAIL INFORMATION CARD
        # ----------------------------------------------------
        email_card = tk.Frame(scroll_frame, bg="#1e293b", highlightbackground="#334155", highlightthickness=1, padx=12, pady=10)
        email_card.pack(fill="x", pady=(0, 10))

        lbl_email_title = tk.Label(email_card, text="EMAIL INFORMATION", font=("Segoe UI", 8, "bold"), fg="#cbd5e1", bg="#1e293b")
        lbl_email_title.pack(anchor="w", pady=(0, 4))

        lbl_email_helper = tk.Label(email_card, text="Enter a public/business contact email", font=("Segoe UI", 8), fg="#94a3b8", bg="#1e293b")
        lbl_email_helper.pack(anchor="w", pady=(0, 6))

        self.entry_email = tk.Entry(
            email_card,
            font=("Segoe UI", 10),
            bg="#0f172a",
            fg="#f8fafc",
            insertbackground="#f8fafc",
            highlightbackground="#475569",
            highlightcolor="#8b5cf6",
            highlightthickness=1,
            bd=0,
            relief="flat",
        )
        self.entry_email.pack(fill="x", ipady=6, pady=(0, 4))
        def _on_email_paste(event=None):
            try:
                clip = self.root.clipboard_get()
                if clip:
                    clean_clip = clip.strip()
                    if self._has_placeholder:
                        self.entry_email.delete(0, "end")
                        self.entry_email.config(fg="#f8fafc")
                        self._has_placeholder = False
                    self.entry_email.insert(tk.INSERT, clean_clip)
                return "break"
            except Exception:
                pass

        self.entry_email.bind("<Control-v>", _on_email_paste)
        self.entry_email.bind("<Control-V>", _on_email_paste)
        self.entry_email.bind("<Shift-Insert>", _on_email_paste)
        self.entry_email.bind("<Return>", lambda evt: self._handle_save_and_next())
        self.entry_email.bind("<FocusIn>", self._on_entry_focus_in)
        self.entry_email.bind("<FocusOut>", self._on_entry_focus_out)

        self.label_status = tk.Label(email_card, text="", font=("Segoe UI", 9), fg="#ef4444", bg="#1e293b", wraplength=wrap_w, justify="left")
        self.label_status.pack(anchor="w")

        # ----------------------------------------------------
        # 5. ACTION BUTTONS (SAVE & REJECT)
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
            command=self._handle_save_and_next,
        )
        self.btn_save.pack(fill="x", pady=(0, 8))

        self.btn_reject = tk.Button(
            scroll_frame,
            text="✕  REJECT & NEXT",
            font=("Segoe UI", 11, "bold"),
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            pady=9,
            cursor="hand2",
            command=self._handle_reject_and_next,
        )
        self.btn_reject.pack(fill="x", pady=(0, 10))

        # ----------------------------------------------------
        # 6. SECONDARY ACTION BROWSER BUTTON
        # ----------------------------------------------------
        self.btn_reopen = tk.Button(
            scroll_frame,
            text="↻  REOPEN CHANNEL BROWSER",
            font=("Segoe UI", 9, "bold"),
            bg="#334155",
            fg="#f8fafc",
            activebackground="#475569",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            pady=7,
            cursor="hand2",
            command=self._handle_reopen_browser,
        )
        self.btn_reopen.pack(fill="x", pady=(0, 10))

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
        self.root.mainloop()

    def close_workspace_and_shutdown(self) -> None:
        """
        Initiates asynchronous workspace closure and clean Playwright browser shutdown.
        Can be invoked by WM_DELETE_WINDOW or automatically upon queue completion.
        Idempotent: guarded by self._is_closing.
        """
        if getattr(self, "_is_closing", False):
            return
        self._is_closing = True
        log_perf("workspace_close_requested")
        logger.info("[GUI] Closing AI Thumbnail Studio Creator Outreach Workspace window...")

        # Hide/destroy Tkinter workspace shell immediately so window disappears from screen instantly
        try:
            if getattr(self, "root", None):
                self.root.withdraw()
                self.root.destroy()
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

    def _on_entry_focus_in(self, event) -> None:
        if self._has_placeholder and self.entry_email:
            self.entry_email.delete(0, "end")
            self.entry_email.config(fg="#f8fafc")
            self._has_placeholder = False

    def _on_entry_focus_out(self, event) -> None:
        if self.entry_email and not self.entry_email.get().strip():
            self._set_placeholder()

    def _set_placeholder(self) -> None:
        if self.entry_email:
            self.entry_email.delete(0, "end")
            self.entry_email.insert(0, self._placeholder_text)
            self.entry_email.config(fg="#64748b")
            self._has_placeholder = True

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

        if item is None:
            if self.label_creator_counter:
                self.label_creator_counter.config(text=f"Creator {summary.completed} / {summary.total}")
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
            self.entry_email.delete(0, "end")
            self._set_placeholder()

        if self.label_status:
            self.label_status.config(text="")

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
        if getattr(self, "_is_busy", False) or not self.entry_email:
            logger.debug("[GUI] Save & Next ignored: UI is currently busy")
            return

        raw_email = self.entry_email.get()
        if self._has_placeholder or raw_email.strip() == self._placeholder_text:
            raw_email = ""

        clean_email = raw_email.strip()
        if clean_email and not is_valid_email_syntax(clean_email):
            if self.label_status:
                self.label_status.config(text="Please enter a valid email address (e.g. name@example.com)", fg="#ef4444")
            return

        self._set_ui_busy(True, "Saving email...")
        t_start = time.perf_counter()

        def _bg_save_worker():
            try:
                code, msg, summary = self.service.validate_and_save_email(clean_email, force_duplicate=False)

                if code == "DUPLICATE_WARNING":
                    def _prompt_dup():
                        import tkinter.messagebox as mb
                        proceed = mb.askyesno("Duplicate Email Warning", f"{msg}\n\nDo you want to use this email anyway?")
                        if proceed:
                            def _bg_force():
                                c2, m2, s2 = self.service.validate_and_save_email(clean_email, force_duplicate=True)
                                if self.root:
                                    self.root.after(0, lambda: self._on_action_complete(c2, m2, s2, t_start, "save"))
                            import threading
                            threading.Thread(target=_bg_force, daemon=True, name="bg_save_force_worker").start()
                        else:
                            self._set_ui_busy(False, "")
                    if self.root:
                        self.root.after(0, _prompt_dup)
                else:
                    if self.root:
                        self.root.after(0, lambda: self._on_action_complete(code, msg, summary, t_start, "save"))
            except Exception as exc:
                logger.error(f"[GUI] Error in background save worker: {exc}")
                if self.root:
                    self.root.after(0, lambda: self._on_action_error(str(exc)))

        import threading
        threading.Thread(target=_bg_save_worker, daemon=True, name="bg_save_worker").start()

    def _handle_reject_and_next(self) -> None:
        if getattr(self, "_is_busy", False):
            logger.debug("[GUI] Reject & Next ignored: UI is currently busy")
            return

        self._set_ui_busy(True, "Rejecting creator...")
        t_start = time.perf_counter()

        def _bg_reject_worker():
            try:
                code, msg, summary = self.service.reject_creator()
                if self.root:
                    self.root.after(0, lambda: self._on_action_complete(code, msg, summary, t_start, "reject"))
            except Exception as exc:
                logger.error(f"[GUI] Error in background reject worker: {exc}")
                if self.root:
                    self.root.after(0, lambda: self._on_action_error(str(exc)))

        import threading
        threading.Thread(target=_bg_reject_worker, daemon=True, name="bg_reject_worker").start()

    def _on_action_complete(self, code: str, msg: str, summary: Any, t_start: float, action_type: str) -> None:
        duration_ms = (time.perf_counter() - t_start) * 1000.0
        logger.info(f"[UI-BLOCK] event={action_type}_completed duration_ms={duration_ms:.2f}ms code={code}")
        self._set_ui_busy(False, "")

        if code == "SUCCESS":
            self._update_ui_state(self.service.current_item, summary)
            if self.service and self.service.browser_launcher:
                self._sync_browser_toolbar_state()
        else:
            if self.label_status:
                self.label_status.config(text=msg, fg="#ef4444")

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

        print("\n========================================")
        print("EMAIL RESEARCH COMPLETE")
        print(f"Total:     {summary.total}")
        print(f"Completed: {summary.completed}")
        print(f"Rejected:  {summary.rejected}")
        print(f"Remaining: {summary.remaining}")
        print("========================================\n")
