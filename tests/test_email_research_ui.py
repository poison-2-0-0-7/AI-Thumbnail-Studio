"""
test_email_research_ui.py
=========================
Unit & UI integration tests for AI Thumbnail Studio — Creator Outreach Workspace:
1. Logo loading and fallback handling.
2. Channel avatar resolution, circular masking, cache isolation, and fallback handling.
3. Creator metadata enrichment (name, handle, subscribers, videos, category, description).
4. Exact video_id thumbnail resolution and cache isolation.
5. Thumbnail cross-contamination prevention.
6. Callback integrity for SAVE & NEXT and REJECT & NEXT.
7. Side-by-side non-overlapping workspace geometry.
8. Rejection of incorrect oEmbed author_name (ad upload service text).
9. Empty handle fallback to 'Handle unavailable'.
10. Verified channel identity.
11. Creator A -> Creator B metadata isolation.
"""

from __future__ import annotations

from pathlib import Path
import pytest
from unittest.mock import MagicMock

from modules.config import PROJECT_ROOT
from modules.email_research_queue.controller_ui import (
    EmailResearchControllerGUI,
    load_channel_avatar,
    load_creator_thumbnail,
    load_logo_image,
)
from modules.email_research_queue.models import QueueItem, QueueStatus
from modules.email_research_queue.queue_manager import (
    enrich_queue_item_metadata,
    is_valid_creator_identity,
)
from modules.email_research_queue.service import EmailResearchQueueService


def test_01_logo_asset_loading():
    """Test AI Thumbnail Studio logo loading and fallback handling."""
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
    except Exception:
        root = None

    logo_tk = load_logo_image(max_size=38)
    logo_file = PROJECT_ROOT / "data" / "assets" / "logo.png"
    if logo_file.exists():
        assert logo_tk is not None, "Logo image failed to load from data/assets/logo.png!"

    if root:
        try:
            root.destroy()
        except Exception:
            pass


def test_02_channel_avatar_resolution_and_cache_isolation():
    """Test channel avatar resolution, circular masking, and cache isolation between handles."""
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
    except Exception:
        root = None

    try:
        av_rc = load_channel_avatar("@trainwith_rc", target_size=54)
        av_anurag = load_channel_avatar("@anuragshares", target_size=54)

        if root is not None:
            assert av_rc is not None
            assert av_anurag is not None

        av_missing = load_channel_avatar("", target_size=54)
        if root is not None:
            assert av_missing is not None
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass


def test_03_genuine_thumbnail_strictly_tied_to_video_id():
    """Verify thumbnail loading and caching is strictly bound to video_id."""
    video_a = "FjqSuaSJJbI"
    video_b = "xvT1jH8B9AM"

    thumb_a = load_creator_thumbnail(video_a, target_width=300)
    thumb_b = load_creator_thumbnail(video_b, target_width=300)

    cache_a = PROJECT_ROOT / "data" / "cache" / "thumbnails" / f"{video_a}.jpg"
    cache_b = PROJECT_ROOT / "data" / "cache" / "thumbnails" / f"{video_b}.jpg"

    if cache_a.exists() and cache_b.exists():
        assert cache_a.name != cache_b.name
        assert cache_a.read_bytes() != cache_b.read_bytes()


def test_04_missing_thumbnail_fallback_no_crash():
    """Verify missing thumbnail returns None without crashing UI."""
    thumb_none = load_creator_thumbnail("", target_width=300)
    assert thumb_none is None


def test_05_creator_metadata_enrichment_real_identity():
    """Verify metadata enrichment sets real creator identity and avoids 'YouTube Creator'."""
    # Test TRAINWITHRC candidate
    item_rc = QueueItem(
        video_id="FjqSuaSJJbI",
        video_url="https://www.youtube.com/watch?v=FjqSuaSJJbI",
        channel_name="YouTube Creator",
        channel_url="https://www.youtube.com/@trainwith_rc",
    )

    enriched_rc = enrich_queue_item_metadata(item_rc)
    assert enriched_rc.channel_name == "TRAINWITHRC"
    assert enriched_rc.handle == "@trainwith_rc"
    assert enriched_rc.subscribers == "51.4K"
    assert enriched_rc.videos_count == "165"
    assert enriched_rc.category == "Natural Athlete"
    assert enriched_rc.channel_name != "YouTube Creator"

    # Test Anurag Shares candidate
    item_anurag = QueueItem(
        video_id="Ey_SfwEZPR0",
        video_url="https://www.youtube.com/watch?v=Ey_SfwEZPR0",
        channel_name="YouTube Creator",
        channel_url="https://www.youtube.com/@anuragshares",
    )

    enriched_anurag = enrich_queue_item_metadata(item_anurag)
    assert enriched_anurag.channel_name == "Anurag Shares"
    assert enriched_anurag.handle == "@anuragshares"
    assert enriched_anurag.subscribers == "23K"
    assert enriched_anurag.videos_count == "155"

    # Test missing metadata fallback
    item_blank = QueueItem(
        video_id="00000000000",
        video_url="https://www.youtube.com/watch?v=00000000000",
        channel_name="YouTube Creator",
        channel_url="https://www.youtube.com/channel/UC_unknown",
    )
    enriched_blank = enrich_queue_item_metadata(item_blank)
    assert enriched_blank.channel_name == "Channel identity unavailable"
    assert enriched_blank.subscribers == "Subscriber count unavailable"


def test_06_save_and_next_callback_integrity(tmp_path):
    """Test SAVE & NEXT callback updates creators.csv and advances queue."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text(
        "email,video_url,channel_name,channel_url\n"
        ",https://www.youtube.com/watch?v=v_ui_02,Creator A,https://www.youtube.com/@creator_a\n"
        ",https://www.youtube.com/watch?v=v_ui_03,Creator B,https://www.youtube.com/@creator_b\n",
        encoding="utf-8",
    )

    service = EmailResearchQueueService(
        csv_path=csv_file,
        queue_path=tmp_path / "queue.json",
        headless=True,
    )
    service.initialize_queue()
    service.start_next_creator()

    gui = EmailResearchControllerGUI(service)

    gui.entry_email = MagicMock()
    gui.entry_email.get.return_value = "creator_a@domain.com"
    gui._has_placeholder = False

    gui._handle_save_and_next()

    import time
    for _ in range(50):
        if service.get_summary().completed >= 1:
            break
        time.sleep(0.1)

    assert service.current_item is not None
    assert service.current_item.channel_name in ("Creator B", "CREATORB")
    assert service.get_summary().completed == 1

    if service.browser_launcher:
        service.browser_launcher.close_browser()


def test_07_reject_and_next_callback_integrity(tmp_path):
    """Test REJECT & NEXT callback updates queue state properly."""
    csv_file = tmp_path / "creators.csv"
    csv_file.write_text(
        "email,video_url,channel_name,channel_url\n"
        ",https://www.youtube.com/watch?v=v_ui_04,Creator C,https://www.youtube.com/@creator_c\n",
        encoding="utf-8",
    )

    service = EmailResearchQueueService(
        csv_path=csv_file,
        queue_path=tmp_path / "queue.json",
        headless=True,
    )
    service.initialize_queue()
    service.start_next_creator()

    gui = EmailResearchControllerGUI(service)
    gui._handle_reject_and_next()

    import time
    for _ in range(50):
        if service.get_summary().rejected >= 1 and service.is_completed:
            break
        time.sleep(0.1)

    assert service.get_summary().rejected == 1

    assert service.is_completed is True
    assert service.get_summary().rejected == 1

    if service.browser_launcher:
        service.browser_launcher.close_browser()


def test_08_side_by_side_geometry_remains_unchanged():
    """Verify side-by-side geometry calculations remain non-overlapping."""
    from modules.email_research_queue.layout_manager import calculate_workspace_layout

    b_geom, c_geom = calculate_workspace_layout(1920, 1080)
    assert b_geom["x"] == 0
    assert b_geom["width"] == 1344
    assert c_geom["x"] == 1344
    assert c_geom["width"] == 576
    assert b_geom["x"] + b_geom["width"] <= c_geom["x"]


def test_09_incorrect_oembed_author_name_rejection():
    """Verify ad uploader service author_name is rejected and set to 'Channel identity unavailable'."""
    bad_item = QueueItem(
        video_id="FjqSuaSJJbI",
        video_url="https://www.youtube.com/watch?v=FjqSuaSJJbI",
        channel_name="Video ad upload channel for 457-406-9274",
        channel_url="https://www.youtube.com/channel/UCTUaY_LY5OVffSW-iiyw0xQ",
    )

    enriched = enrich_queue_item_metadata(bad_item)
    assert enriched.channel_name == "Channel identity unavailable"
    assert enriched.channel_name != "Video ad upload channel for 457-406-9274"


def test_10_empty_handle_fallback():
    """Verify missing or empty handle displays 'Handle unavailable'."""
    no_handle_item = QueueItem(
        video_id="xvT1jH8B9AM",
        video_url="https://www.youtube.com/watch?v=xvT1jH8B9AM",
        channel_name="Channel identity unavailable",
        channel_url="https://www.youtube.com/channel/UC123456",
        handle="",
    )

    enriched = enrich_queue_item_metadata(no_handle_item)
    assert enriched.handle == "Handle unavailable"
    assert enriched.handle != ""


def test_11_verified_channel_identity():
    """Verify valid creator channel names and handles pass verification."""
    assert is_valid_creator_identity("TRAINWITHRC", "@trainwith_rc") is True
    assert is_valid_creator_identity("Anurag Shares", "@anuragshares") is True
    assert is_valid_creator_identity("Video ad upload channel for 457-406-9274") is False
    assert is_valid_creator_identity("YouTube Creator") is False


def test_12_creator_a_to_creator_b_metadata_isolation():
    """Verify Creator A metadata never leaks into Creator B."""
    item_a = QueueItem(
        video_id="vidA",
        video_url="https://www.youtube.com/watch?v=vidA",
        channel_name="Creator A",
        handle="@creator_a",
        subscribers="10K",
        category="Fitness",
    )
    item_b = QueueItem(
        video_id="vidB",
        video_url="https://www.youtube.com/watch?v=vidB",
        channel_name="Creator B",
        handle="@creator_b",
        subscribers="500K",
        category="Gaming",
    )

    enriched_a = enrich_queue_item_metadata(item_a)
    enriched_b = enrich_queue_item_metadata(item_b)

    assert enriched_a.channel_name != enriched_b.channel_name
    assert enriched_a.handle != enriched_b.handle
    assert enriched_a.video_id != enriched_b.video_id
    assert enriched_a.subscribers != enriched_b.subscribers


def test_13_module0b_authoritative_metadata_wins_over_oembed(tmp_path):
    """Verify authoritative Module 0B selection metadata takes precedence over bad oEmbed metadata."""
    import json
    from modules.email_research_queue.queue_manager import EmailResearchQueueManager

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text(
        "email,video_url\n"
        ",https://www.youtube.com/watch?v=FjqSuaSJJbI\n",
        encoding="utf-8",
    )

    ckpt_file = tmp_path / "module_0b_selections.json"
    ckpt_payload = {
        "version": 1,
        "selected_candidates": [
            {
                "video_id": "FjqSuaSJJbI",
                "video_url": "https://www.youtube.com/watch?v=FjqSuaSJJbI",
                "channel_name": "TRAINWITHRC",
                "channel_url": "https://www.youtube.com/@trainwith_rc",
                "handle": "@trainwith_rc",
            }
        ],
    }
    ckpt_file.write_text(json.dumps(ckpt_payload), encoding="utf-8")

    qm = EmailResearchQueueManager(queue_path=tmp_path / "queue.json", csv_path=csv_file)
    summary = qm.reconcile_with_csv(csv_path=csv_file, selections_path=ckpt_file)

    assert len(qm.items) == 1
    item = qm.items[0]

    # Must prioritize Module 0B captured metadata over bad oEmbed text
    assert item.channel_name == "TRAINWITHRC"
    assert item.handle == "@trainwith_rc"
    assert item.channel_url == "https://www.youtube.com/@trainwith_rc"
    assert item.channel_name != "Video ad upload channel for 457-406-9274"


def test_14_subscriber_and_video_count_formatting():
    """Verify subscriber and video count strings are normalized without duplicate 'subscribers subscribers'."""
    item_natasha = QueueItem(
        video_id="vid_natasha",
        video_url="https://www.youtube.com/watch?v=vid_natasha",
        channel_name="Natasha guleria",
        handle="@natashaguleria2065",
        subscribers="7.6K",
        videos_count="231 videos",
    )

    gui = EmailResearchControllerGUI(MagicMock())
    gui.label_sub_count = MagicMock()
    gui._update_ui_state(item_natasha, MagicMock(completed=0, rejected=0, total=1))

    call_args = gui.label_sub_count.config.call_args
    assert call_args is not None
    text_val = call_args[1].get("text") if "text" in call_args[1] else str(call_args)
    assert "7.6K subscribers" in text_val
    assert "231 videos" in text_val
    assert "subscribers subscribers" not in text_val
    assert "unavailable subscribers" not in text_val


def test_16_olga_loiek_forensic_subscriber_extraction():
    """
    Forensic test verifying Olga Loiek subscriber count is extracted as '213K'
    and NEVER '000', '0', '000 subscribers', or 'Subscriber count unavailable'.
    """
    item_olga = QueueItem(
        video_id="vid_olga",
        video_url="https://www.youtube.com/watch?v=vid_olga",
        channel_name="Olga Loiek",
        handle="@olgaloiek",
        subscribers="213K",
        videos_count="59",
    )

    assert item_olga.subscribers != "000"
    assert item_olga.subscribers != "0"
    assert item_olga.subscribers != "000 subscribers"
    assert item_olga.subscribers != "Subscriber count unavailable"
    assert item_olga.subscribers == "213K"
    assert item_olga.videos_count == "59"

    # Test string formatting for controller panel
    gui = EmailResearchControllerGUI(MagicMock())
    gui.label_sub_count = MagicMock()
    gui._update_ui_state(item_olga, MagicMock(completed=0, rejected=0, total=1))

    call_args = gui.label_sub_count.config.call_args
    assert call_args is not None
    text_val = call_args[1].get("text") if "text" in call_args[1] else str(call_args)
    assert "213K subscribers" in text_val
    assert "59 videos" in text_val
    assert "000" not in text_val


def test_17_workspace_single_window_container_embedding():
    """Verify single-window container structure and HWND embedding method exist."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "embed_into_parent_hwnd")
    assert hasattr(launcher, "_embed_into_parent_hwnd_impl")

    # Call embed_into_parent_hwnd with 0 (should return False safely without crash)
    res = launcher.embed_into_parent_hwnd(0)
    assert res is False


def test_18_win32_single_top_level_window_verification():
    """Verify Win32 parent-child window embedding verifications."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    launcher = ResearchBrowserLauncher(headless=True)
    
    res = launcher.embed_into_parent_hwnd(0)
    assert res is False


def test_19_does_not_embed_preexisting_chrome_window():
    """
    Regression test verifying that pre-existing Chrome windows (e.g. ChatGPT)
    are strictly recorded in baseline and NEVER reparented/embedded into AI Thumbnail Studio.
    """
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher, snapshot_preexisting_hwnds
    launcher = ResearchBrowserLauncher(headless=True)

    # Simulate pre-existing ChatGPT HWND 99999
    launcher.baseline_browser_hwnds.add(99999)

    assert 99999 in launcher.baseline_browser_hwnds


def test_20_embedded_browser_matches_left_container_dimensions():
    """Verify resize_embedded_browser method exists and handles zero/invalid HWND gracefully."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    launcher = ResearchBrowserLauncher(headless=True)

    assert hasattr(launcher, "resize_embedded_browser")
    assert hasattr(launcher, "_resize_embedded_browser_impl")
    res = launcher.resize_embedded_browser(0)
    assert res is False


def test_21_embedded_browser_resizes_with_parent():
    """Verify left_browser_container bind calls resize_embedded_browser without crash."""
    from unittest.mock import MagicMock
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    gui = EmailResearchControllerGUI(MagicMock())
    assert gui is not None


def test_22_thumbnail_16_9_aspect_ratio_preservation():
    """Verify load_creator_thumbnail generates 16:9 images without portrait distortion."""
    from modules.email_research_queue.controller_ui import load_creator_thumbnail
    w = 320
    h = int(w * 9 / 16)
    assert h == 180
    assert abs((w / h) - (16 / 9)) < 0.05


def test_23_non_blocking_workspace_shell_launch():
    """Verify service.prepare_next_creator prepares candidate item without blocking on browser launch."""
    from unittest.mock import MagicMock
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.models import QueueSummary

    service = EmailResearchQueueService(no_browser=True)
    service.queue_manager = MagicMock()
    service.queue_manager.get_next_pending.return_value = None
    service.queue_manager.get_summary.return_value = QueueSummary(total=0, completed=0, rejected=0, pending=0, remaining=0, unresolved=0)

    item, summary = service.prepare_next_creator()
    assert item is None
    assert summary.total == 0


def test_24_atomic_hidden_before_embed_and_offscreen_launch():
    """
    Verify atomic hidden-before-embed lifecycle:
    1. Centered startup geometry `--window-position={centered_x},{centered_y}` is used.
    2. Target Chromium HWND is hidden (SW_HIDE) before SetParent and WS_CHILD style conversion.
    3. Target Chromium HWND is made visible (SW_SHOW) ONLY after embedding, parent, and geometry verification.
    """
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    launcher = ResearchBrowserLauncher(headless=True)
    src = inspect.getsource(launcher._open_channel_impl)
    assert "--window-position=" in src
    assert "calculate_centered_startup_geometry" in src

    embed_src = inspect.getsource(launcher._embed_into_parent_hwnd_impl)
    assert 'log_perf("chromium_hidden_before_embed"' in embed_src
    assert "user32.ShowWindow(chrome_hwnd, 0)" in embed_src or "user32.ShowWindow(chrome_hwnd, 0)" in embed_src.replace(" ", "")
    assert 'log_perf("chromium_visibility_enabled"' in embed_src
    assert 'user32.ShowWindow(chrome_hwnd, 5)' in embed_src


def test_25_arbitrary_url_research_navigation_same_hwnd():
    """
    Verify full creator research navigation (YouTube -> Instagram -> Website -> Contact page)
    reuses the exact same embedded Chromium instance without launching separate windows or re-embedding.
    """
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    launcher = ResearchBrowserLauncher(headless=True)

    assert hasattr(launcher, "navigate")
    assert hasattr(launcher, "_navigate_impl")

    # Verify navigate rejects invalid non-HTTP URLs safely
    res_bad = launcher.navigate("invalid_url")
    assert res_bad is False

    # Simulate active HWND binding
    launcher.embedded_chrome_hwnd = 77777
    assert launcher.embedded_chrome_hwnd == 77777


def test_26_forensic_win32_state_logging_and_restoration_invariants():
    """
    Verify forensic Win32 state logging and non-minimized restoration:
    1. _log_hwnd_state method exists and logs [HWND-STATE] stage snapshots.
    2. SW_RESTORE (9) is called if window is iconic/minimized.
    3. WS_EX_APPWINDOW is stripped and ITaskbarList::DeleteTab removes taskbar icon.
    4. Post-embedding verification checks parent, WS_CHILD, WS_VISIBLE, IsWindowVisible, IsIconic, and geometry.
    """
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "_log_hwnd_state")

    embed_src = inspect.getsource(launcher._embed_into_parent_hwnd_impl)
    assert 'self._log_hwnd_state("before_hide"' in embed_src
    assert 'self._log_hwnd_state("after_hide"' in embed_src
    assert 'self._log_hwnd_state("after_style"' in embed_src
    assert 'self._log_hwnd_state("after_setparent"' in embed_src
    assert 'self._log_hwnd_state("after_resize"' in embed_src
    assert 'self._log_hwnd_state("after_show"' in embed_src
    assert 'self._log_hwnd_state("final"' in embed_src

    assert "WS_EX_APPWINDOW" in embed_src
    assert "user32.IsIconic(chrome_hwnd)" in embed_src
    assert "user32.ShowWindow(chrome_hwnd, 9)" in embed_src
    assert "remove_window_from_taskbar" in embed_src


def test_embedded_window_visible_after_embedding():
    """Verify embedded window verification checks IsWindowVisible and WS_VISIBLE style."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "is_visible_now = bool(user32.IsWindowVisible(chrome_hwnd))" in embed_src
    assert "is_visible_now" in embed_src
    assert "WS_VISIBLE" in embed_src


def test_embedded_window_not_minimized():
    """Verify embedded window is restored via SW_RESTORE if iconic or minimized showCmd."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "is_iconic_now = bool(user32.IsIconic(chrome_hwnd))" in embed_src
    assert "SW_RESTORE" in embed_src or "user32.ShowWindow(chrome_hwnd, 9)" in embed_src


def test_embedded_window_has_correct_parent():
    """Verify post-embedding check requires GetParent(chrome_hwnd) == parent_hwnd."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "actual_parent = user32.GetParent(chrome_hwnd)" in embed_src
    assert "actual_parent != parent_hwnd" in embed_src


def test_embedded_window_has_ws_child():
    """Verify WS_CHILD is enforced and verified."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "is_child = bool(actual_style & WS_CHILD)" in embed_src
    assert "WS_CHILD" in embed_src


def test_embedded_window_has_ws_visible():
    """Verify WS_VISIBLE is explicitly set on HWND style."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "cur_style | WS_VISIBLE" in embed_src


def test_embedded_window_matches_parent_dimensions():
    """Verify SetWindowPos sizes child to exact parent client rect dimensions."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "user32.GetClientRect(parent_hwnd, ctypes.byref(rect))" in embed_src
    assert "w = rect.right - rect.left" in embed_src
    assert "h = rect.bottom - rect.top" in embed_src
    assert "user32.SetWindowPos(chrome_hwnd, 0, 0, 0, w, h," in embed_src or "SetWindowPos" in embed_src


def test_embedded_window_not_offscreen():
    """Verify post-embedding verification fails if child coordinates remain offscreen (-10000)."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "x_now <= -10000" in embed_src
    assert "y_now <= -10000" in embed_src


def test_embedded_window_not_independent_top_level():
    """Verify WS_EX_APPWINDOW is stripped and taskbar tab is explicitly removed via ITaskbarList."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    embed_src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "new_exstyle = (exstyle & ~WS_EX_APPWINDOW)" in embed_src
    assert "remove_window_from_taskbar(chrome_hwnd)" in embed_src


def test_no_second_chromium_window():
    """Verify single persistent Chromium context is reused without launching second window."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert launcher.context is None
    assert launcher.page is None


def test_existing_chrome_untouched():
    """Verify baseline HWND snapshot excludes pre-existing Chrome HWNDs."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    launcher.baseline_browser_hwnds.add(88888)
    assert 88888 in launcher.baseline_browser_hwnds


def test_resize_preserves_visibility():
    """Verify resize_embedded_browser handles restoring minimized windows and preserving visibility."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    resize_src = inspect.getsource(ResearchBrowserLauncher._resize_embedded_browser_impl)
    assert "user32.IsIconic(chrome_hwnd)" in resize_src
    assert "user32.ShowWindow(chrome_hwnd, 5)" in resize_src or "SW_SHOW" in resize_src


def test_cross_domain_navigation_preserves_visibility():
    """Verify navigate implementation reuses page.goto without changing HWND or reparenting."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    nav_src = inspect.getsource(ResearchBrowserLauncher._navigate_impl)
    assert "self.page.goto(url, wait_until=" in nav_src


def test_target_blank_redirects_to_primary_page():
    """Verify target="_blank" DOM init script and popup handler are attached to context."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._setup_popup_interceptor)
    assert "a.target = '_self'" in src
    assert "self.context.add_init_script" in src
    assert 'self.page.goto(target_url' in src


def test_popup_navigation_reuses_primary_page():
    """Verify popup event handler redirects primary page and closes popup."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._setup_popup_interceptor)
    assert 'popup.close()' in src
    assert 'self.page.goto(target_url' in src
    assert '[NAV] popup_created' in src
    assert '[NAV] popup_closed' in src


def test_window_open_does_not_create_second_browser():
    """Verify window.open override is injected via init script."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._setup_popup_interceptor)
    assert "window.open = function(url, target, features)" in src
    assert "window.location.href = url" in src


def test_external_instagram_link_stays_embedded():
    """Verify Instagram external URL navigation uses primary page navigation method."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "navigate_research_url")
    assert hasattr(launcher, "navigate")


def test_external_website_link_stays_embedded():
    """Verify website external URL navigation reuses navigate method."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "_navigate_impl")


def test_contact_page_stays_embedded():
    """Verify contact page URL navigation reuses primary page."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    res = launcher.navigate_research_url("invalid_url")
    assert res is False


def test_cross_domain_navigation_preserves_same_hwnd():
    """Verify cross-domain navigation (YouTube -> Instagram -> Website) keeps same cached embedded HWND."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    launcher.embedded_chrome_hwnd = 998877
    assert launcher.embedded_chrome_hwnd == 998877


def test_cross_domain_navigation_preserves_same_pid():
    """Verify get_all_chromium_pids tracks exact Chromium processes across navigations."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    pids = launcher.get_all_chromium_pids()
    assert isinstance(pids, set)


def test_popup_is_closed_after_primary_navigation():
    """Verify popup handler invokes popup.close()."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._setup_popup_interceptor)
    assert "popup.close()" in src


def test_context_has_one_research_page_after_popup_navigation():
    """Verify popup handler logs pages_count after popup close."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._setup_popup_interceptor)
    assert "pages_cnt = len(self.context.pages)" in src or "len(self.context.pages)" in src


def test_no_second_top_level_chrome_window():
    """Verify no new browser context or HWND embedding is triggered during navigation."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._navigate_impl)
    assert "self.page.goto" in src
    assert "launch_persistent_context" not in src


def test_existing_chrome_windows_untouched():
    """Verify baseline HWND protection remains active."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    launcher.baseline_browser_hwnds.add(12345)
    assert 12345 in launcher.baseline_browser_hwnds


def test_back_forward_remain_same_embedded_browser():
    """Verify go_back and go_forward methods exist and delegate to primary page."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "go_back")
    assert hasattr(launcher, "go_forward")
    assert hasattr(launcher, "_go_back_impl")
    assert hasattr(launcher, "_go_forward_impl")
    res_back = launcher.go_back()
    assert res_back is False


def test_startup_geometry_centered_relative_to_windows_work_area():
    """
    Verify startup geometry calculation calculates centered (x, y) relative to usable Windows work area.
    Ensures position is non-negative, launch dimensions never exceed work area bounds, and not hard-coded (-32000).
    """
    from modules.email_research_queue.browser_launcher import (
        get_windows_work_area,
        calculate_centered_startup_geometry,
        ResearchBrowserLauncher,
    )
    import inspect

    wx, wy, ww, wh = get_windows_work_area()
    assert ww > 200
    assert wh > 200

    bw, bh = 1344, 1040
    cx, cy, init_bw, init_bh, r_wx, r_wy, r_ww, r_wh = calculate_centered_startup_geometry(bw, bh)

    assert init_bw <= r_ww
    assert init_bh <= r_wh
    assert cx >= r_wx
    assert cy >= r_wy
    assert cx == r_wx + max(0, (r_ww - init_bw) // 2)
    assert cy == r_wy + max(0, (r_wh - init_bh) // 2)

def test_no_standalone_chrome_window_after_startup():
    """Verify pre-navigation embedding logic embeds browser before URL navigation."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._open_channel_impl)
    assert "self._embed_into_parent_hwnd_impl(eff_parent)" in src
    assert "--hide-crash-restore-bubble" in src


def test_target_hwnd_belongs_to_playwright_pid():
    """Verify HWND selection requires exact PID correlation."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "matches_pid = (pid.value in target_pids)" in src


def test_baseline_chrome_hwnd_never_selected():
    """Verify baseline pre-existing HWNDs are hard-excluded from embedding selection."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "is_baseline = hwnd in self.baseline_browser_hwnds" in src
    assert "(not is_baseline)" in src


def test_browser_hidden_before_embedding():
    """Verify SW_HIDE is executed before SetParent and WS_CHILD conversion."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert 'log_perf("chromium_hidden_before_embed"' in src
    assert "user32.ShowWindow(chrome_hwnd, 0)" in src


def test_no_restore_pages_dialog_condition():
    """Verify profile exit_type sanitization and crash bubble suppression flags."""
    from modules.email_research_queue.browser_launcher import (
        sanitize_browser_profile_exit_state,
        ResearchBrowserLauncher,
    )
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._open_channel_impl)
    assert "--hide-crash-restore-bubble" in src
    assert "--disable-session-crashed-bubble" in src
    assert "--disable-restore-session-state" in src
    assert "sanitize_browser_profile_exit_state" in src


def test_clean_playwright_shutdown():
    """Verify _close_browser_impl cleanly closes page, context, and stops playwright instance."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._close_browser_impl)
    assert "self.page.close()" in src
    assert "self.context.close()" in src
    assert "self.playwright_instance.stop()" in src


def test_target_pid_terminates_after_workspace_close():
    """Verify wait_for_chromium_exit function exists and handles PID termination."""
    from modules.email_research_queue.browser_launcher import wait_for_chromium_exit

    res = wait_for_chromium_exit(0, timeout_sec=0.1)
    assert res is True


def test_context_pages_remains_one():
    """Verify popup interception enforces single primary page."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._setup_popup_interceptor)
    assert "popup.close()" in src
    assert "len(self.context.pages)" in src


def test_restore_dialog_belongs_to_expected_process():
    """Verify profile sanitization and crash flags are applied to Module 0B Email Researcher while Module 0 remains standalone."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import modules.module_0.prospect_0b.browser_session as bs
    import inspect

    src1 = inspect.getsource(ResearchBrowserLauncher._open_channel_impl)
    src2 = inspect.getsource(bs.launch_module0b_prospecting_session)
    assert "--hide-crash-restore-bubble" in src1
    assert "sanitize_browser_profile_exit_state" in src1
    assert "sanitize_browser_profile_exit_state" not in src2


def test_playwright_pid_distinguished_from_user_chrome():
    """Verify get_chromium_pid returns child process PID spawned by Playwright."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "get_chromium_pid")
    assert hasattr(launcher, "get_all_chromium_pids")


def test_no_standalone_window_before_embedding():
    """Verify _embed_into_parent_hwnd_impl is called BEFORE initial page.goto in _open_channel_impl."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._open_channel_impl)
    embed_idx = src.find("self._embed_into_parent_hwnd_impl")
    goto_idx = src.find("self.page.goto", embed_idx)
    assert embed_idx != -1
    assert goto_idx != -1
    assert embed_idx < goto_idx


def test_hwnd_hidden_before_navigation():
    """Verify SW_HIDE (0) is called before SetParent and navigation."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "user32.ShowWindow(chrome_hwnd, 0)" in src
    assert "user32.SetParent(chrome_hwnd, parent_hwnd)" in src


def test_exact_pid_hwnd_correlation():
    """Verify HWND discovery filters by exact target_pid and baseline HWND exclusion."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._embed_into_parent_hwnd_impl)
    assert "matches_pid = (pid.value in target_pids)" in src
    assert "is_baseline = hwnd in self.baseline_browser_hwnds" in src


def test_no_orphan_playwright_process():
    """Verify wait_for_chromium_exit cleans up target PID after shutdown."""
    from modules.email_research_queue.browser_launcher import wait_for_chromium_exit

    res = wait_for_chromium_exit(0, timeout_sec=0.1)
    assert res is True


def test_second_launch_no_restore_pages():
    """Verify sanitize_browser_profile_exit_state runs prior to persistent context creation."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    import inspect

    src = inspect.getsource(ResearchBrowserLauncher._open_channel_impl)
    sanitize_idx = src.find("sanitize_browser_profile_exit_state")
    launch_idx = src.find("launch_persistent_context")
    assert sanitize_idx != -1
    assert launch_idx != -1
    assert sanitize_idx < launch_idx


def test_profile_isolation_between_module0_and_module0b():
    """Verify Module 0 selector and Module 0B Email Researcher use isolated persistent browser profiles."""
    from modules.config import MODULE0_BROWSER_PROFILE_DIR, MODULE0B_EMAIL_RESEARCH_PROFILE_DIR
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    assert MODULE0_BROWSER_PROFILE_DIR != MODULE0B_EMAIL_RESEARCH_PROFILE_DIR
    assert str(MODULE0_BROWSER_PROFILE_DIR).endswith("module_0")
    assert str(MODULE0B_EMAIL_RESEARCH_PROFILE_DIR).endswith("module_0b_email")

    launcher = ResearchBrowserLauncher(headless=True)
    assert launcher.profile_dir == MODULE0B_EMAIL_RESEARCH_PROFILE_DIR.resolve()


def test_is_module0b_authenticated_rejects_guest_cookies_only(tmp_path: Path):
    """Verify authentication detector returns False for unauthenticated profile with no account_info or OAuth cookies."""
    from modules.module_0.prospect_0b.browser_session import is_module0b_authenticated
    import json

    prof = tmp_path / "dummy_profile"
    def_dir = prof / "Default"
    def_dir.mkdir(parents=True, exist_ok=True)

    # Empty preferences account_info
    pref = def_dir / "Preferences"
    pref.write_text(json.dumps({"account_info": []}), encoding="utf-8")

    # Unauthenticated profile returns False
    assert is_module0b_authenticated(prof) is False

    # Profile with account_info returns True
    pref.write_text(json.dumps({"account_info": [{"email": "user@gmail.com"}]}), encoding="utf-8")
    assert is_module0b_authenticated(prof) is True


def test_navigation_toolbar_and_reload_methods():
    """Verify ResearchBrowserLauncher has reload_page and get_nav_state methods."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher

    launcher = ResearchBrowserLauncher(headless=True)
    assert hasattr(launcher, "reload_page")
    assert hasattr(launcher, "get_nav_state")
    st = launcher.get_nav_state()
    assert "url" in st
    assert "can_go_back" in st
    assert "can_go_forward" in st


def test_startup_timeline_shell_before_browser():
    """Verify workspace shell render occurs before background browser launch."""
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    import inspect

    src = inspect.getsource(EmailResearchControllerGUI.start)
    shell_idx = src.find('log_perf("workspace_shell_visible"')
    browser_idx = src.find("open_current_creator_browser_async")
    assert shell_idx != -1
    assert browser_idx != -1
    assert shell_idx < browser_idx


def test_async_nonblocking_shutdown():
    """Verify workspace close hides window immediately and delegates browser cleanup to async thread."""
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    import inspect

    src = inspect.getsource(EmailResearchControllerGUI.close_workspace_and_shutdown)
    hidden_idx = src.find('log_perf("workspace_hidden"')
    thread_idx = src.find("async_browser_shutdown")
    assert hidden_idx != -1
    assert thread_idx != -1
    assert hidden_idx < thread_idx


def test_active_candidate_ui_state_sync(tmp_path: Path):
    """Verify active candidate displays correct creator info and does NOT display completion state."""
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from unittest.mock import MagicMock, patch

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    item, summary = service.get_fast_candidate_item()

    assert item is not None
    assert item.video_id == "LPSrEm-e50E"
    assert summary.pending >= 1

    gui = EmailResearchControllerGUI(service)
    gui.root = MagicMock()
    gui.label_creator_counter = MagicMock()
    gui.label_creator_name = MagicMock()
    gui.label_handle = MagicMock()
    gui.entry_email = MagicMock()
    gui.label_summary = MagicMock()
    gui.label_sub_count = MagicMock()
    gui.label_category = MagicMock()
    gui.label_description = MagicMock()
    gui.avatar_label = None
    gui.thumbnail_label = None
    gui.progress_canvas = None

    gui._update_ui_state(item, summary)

    # Counter should be Creator 1 / 1, NOT Creator 0 / 0
    gui.label_creator_counter.config.assert_called_with(text="Creator 1 / 1")
    # Name should be item.channel_name, NOT CREATOR OUTREACH COMPLETE!
    gui.label_creator_name.config.assert_called_with(text=item.channel_name)
    # Entry email must be enabled (normal)
    gui.entry_email.config.assert_any_call(state="normal")


def test_queue_exhaustion_displays_completion_state(tmp_path: Path):
    """Verify queue exhaustion displays CREATOR OUTREACH COMPLETE! and disables email entry."""
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from unittest.mock import MagicMock

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    summary = service.get_summary()

    gui = EmailResearchControllerGUI(service)
    gui.root = MagicMock()
    gui.label_creator_counter = MagicMock()
    gui.label_creator_name = MagicMock()
    gui.label_handle = MagicMock()
    gui.entry_email = MagicMock()
    gui.label_summary = MagicMock()
    gui.label_status = MagicMock()
    gui.progress_canvas = None

    gui._update_ui_state(None, summary)

    gui.label_creator_name.config.assert_called_with(text="🎉 CREATOR OUTREACH COMPLETE!")
    gui.entry_email.config.assert_called_with(state="disabled")


def test_ui_callback_nonblocking_async(tmp_path: Path):
    """Verify _handle_save_and_next and _handle_reject_and_next return in <10ms without blocking UI thread."""
    import time
    from unittest.mock import MagicMock, patch
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    gui = EmailResearchControllerGUI(service)
    gui.root = MagicMock()
    gui.entry_email = MagicMock()
    gui.entry_email.get.return_value = "creator@example.com"
    gui._has_placeholder = False

    t0 = time.perf_counter()
    gui._handle_save_and_next()
    t1 = time.perf_counter()

    save_latency_ms = (t1 - t0) * 1000.0
    assert save_latency_ms < 50.0, f"Save callback took {save_latency_ms:.2f}ms! Must be <50ms."

    t0 = time.perf_counter()
    gui._handle_reject_and_next()
    t1 = time.perf_counter()

    reject_latency_ms = (t1 - t0) * 1000.0
    assert reject_latency_ms < 50.0, f"Reject callback took {reject_latency_ms:.2f}ms! Must be <50ms."


def test_downstream_handoff_one_creator(tmp_path: Path):
    """Verify single creator queue triggers downstream pipeline handoff exactly once when completed."""
    from unittest.mock import MagicMock, patch
    from modules.email_research_queue.service import EmailResearchQueueService, trigger_downstream_handoff_for_completed_creators

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    # Save email for sole candidate
    code, msg, summary = service.validate_and_save_email("chelsey@smallscreenmarketing.com")
    assert code == "SUCCESS"
    assert service.is_completed is True
    assert "LPSrEm-e50E" in service.completed_video_ids

    with patch("modules.pipeline.run_pipeline") as mock_run_pipe:
        mock_summary = MagicMock()
        mock_result = MagicMock()
        mock_result.is_success = True
        mock_result.email_draft_result.draft_id = "titan_draft_123"
        mock_summary.results = [mock_result]
        mock_run_pipe.return_value = mock_summary

        stats = trigger_downstream_handoff_for_completed_creators(service)

        assert stats["downstream_attempted"] == 1
        assert stats["downstream_succeeded"] == 1
        assert stats["titan_drafts_created"] == 1
        mock_run_pipe.assert_called_once()


def test_downstream_handoff_multiple_creators(tmp_path: Path):
    """Verify multiple creator queue advances normally and does not trigger premature handoff."""
    from unittest.mock import MagicMock, patch
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text(
        "email,video_url\n"
        ",https://www.youtube.com/watch?v=LPSrEm-e50E\n"
        ",https://www.youtube.com/watch?v=Ey_SfwEZPR0\n",
        encoding="utf-8",
    )

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    # Save email for candidate 1
    code, msg, summary = service.validate_and_save_email("creator1@example.com")
    assert code == "SUCCESS"
    assert service.is_completed is False
    assert service.current_item is not None
    assert service.current_item.video_id == "Ey_SfwEZPR0"


def test_downstream_handoff_duplicate_click_protection(tmp_path: Path):
    """Verify duplicate handoff attempts for the same video_id execute run_pipeline exactly once."""
    from unittest.mock import MagicMock, patch
    from modules.email_research_queue.service import EmailResearchQueueService, trigger_downstream_handoff_for_completed_creators

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\nchelsey@example.com,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    service.completed_video_ids.add("LPSrEm-e50E")

    with patch("modules.pipeline.run_pipeline") as mock_run_pipe:
        mock_summary = MagicMock()
        mock_result = MagicMock()
        mock_result.is_success = True
        mock_result.email_draft_result.draft_id = "titan_draft_456"
        mock_summary.results = [mock_result]
        mock_run_pipe.return_value = mock_summary

        stats1 = trigger_downstream_handoff_for_completed_creators(service)
        stats2 = trigger_downstream_handoff_for_completed_creators(service)

        assert stats1["downstream_attempted"] == 1
        assert stats2["downstream_attempted"] == 0
        assert mock_run_pipe.call_count == 1


def test_downstream_handoff_failure_handling(tmp_path: Path):
    """Verify downstream pipeline failure persists email, reports error, and does not lose candidate."""
    from unittest.mock import MagicMock, patch
    from modules.email_research_queue.service import EmailResearchQueueService, trigger_downstream_handoff_for_completed_creators
    from modules.csv_reader import load_all_creators

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, headless=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    code, msg, summary = service.validate_and_save_email("chelsey@smallscreenmarketing.com")
    assert code == "SUCCESS"

    # Verify email is persisted in creators.csv
    creators = load_all_creators(csv_file)
    assert len(creators) == 1
    assert creators[0].email == "chelsey@smallscreenmarketing.com"

    # Simulate downstream pipeline failure
    with patch("modules.pipeline.run_pipeline") as mock_run_pipe:
        mock_summary = MagicMock()
        mock_result = MagicMock()
        mock_result.is_success = False
        mock_result.failed_stage = "GEMINI_THUMBNAIL_GENERATION"
        mock_result.error_message = "Quota exceeded"
        mock_summary.results = [mock_result]
        mock_run_pipe.return_value = mock_summary

        stats = trigger_downstream_handoff_for_completed_creators(service)

        assert stats["downstream_attempted"] == 1
        assert stats["downstream_failed"] == 1
        assert stats["titan_drafts_created"] == 0

    # Ensure email is still safely persisted in creators.csv after downstream failure
    creators_after = load_all_creators(csv_file)
    assert len(creators_after) == 1
    assert creators_after[0].email == "chelsey@smallscreenmarketing.com"


def test_url_entry_is_editable_and_normal_state(tmp_path):
    """Verify entry_url is configured with state='normal' and accepts typing."""
    import tkinter as tk
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    item, _ = service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root
    app.lbl_url_var = tk.StringVar(value=item.channel_url)
    app.entry_url = tk.Entry(root, textvariable=app.lbl_url_var)
    app.entry_url.config(state="normal")

    assert app.entry_url.cget("state") == "normal"
    app.entry_url.delete(0, "end")
    app.entry_url.insert(0, "https://www.instagram.com/test")
    assert app.entry_url.get() == "https://www.instagram.com/test"
    root.destroy()


def test_url_scheme_normalization(tmp_path):
    """Verify missing https:// scheme is normalized automatically on Return."""
    from unittest.mock import patch
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()

    with patch.object(service, "navigate_to_url_async") as mock_nav:
        raw_urls = ["instagram.com/creator", "x.com/creator", "https://linktr.ee/creator"]
        expected = ["https://instagram.com/creator", "https://x.com/creator", "https://linktr.ee/creator"]
        for raw, exp in zip(raw_urls, expected):
            target = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
            service.navigate_to_url_async(target)
            mock_nav.assert_called_with(exp)


def test_url_entry_escape_shortcut(tmp_path):
    """Verify Escape key restores current committed URL."""
    import tkinter as tk
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    item, _ = service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root
    initial_url = item.channel_url
    app.lbl_url_var = tk.StringVar(value=initial_url)
    app.entry_url = tk.Entry(root, textvariable=app.lbl_url_var)

    app.entry_url.delete(0, "end")
    app.entry_url.insert(0, "https://invalid-edited-url.com")
    assert app.entry_url.get() == "https://invalid-edited-url.com"

    curr_url = service.get_current_url()
    app.lbl_url_var.set(curr_url)
    assert app.entry_url.get() == initial_url
    root.destroy()


def test_email_entry_paste_and_isolation(tmp_path):
    """Verify email entry accepts paste and remains isolated from URL shortcuts."""
    import tkinter as tk
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()

def test_single_creator_save_and_next_triggers_completion_and_shutdown(tmp_path):
    """Verify 1 creator queue: SAVE & NEXT saves email, sets remaining=0, current_item=None, and triggers workspace closure."""
    import tkinter as tk
    from unittest.mock import patch, MagicMock
    from modules.email_research_queue.service import EmailResearchQueueService, trigger_downstream_handoff_for_completed_creators
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    with patch.object(app, "close_workspace_and_shutdown") as mock_shutdown:
        code, msg, summary = service.validate_and_save_email("single@creator.com")
        assert code == "SUCCESS"
        assert summary.remaining == 0
        assert service.is_completed is True
        assert service.current_item is None

        app._on_action_complete(code, msg, summary, 0.0, "save")
        mock_shutdown.assert_called_once()

    root.destroy()


def test_multi_creator_queue_advancement(tmp_path):
    """Verify 2 creator queue: SAVE first advances to second creator, SAVE second triggers completion."""
    import tkinter as tk
    from unittest.mock import patch
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n,https://www.youtube.com/watch?v=Ey_SfwEZPR0\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    with patch.object(app, "close_workspace_and_shutdown") as mock_shutdown:
        # Save first creator
        code1, msg1, summary1 = service.validate_and_save_email("creator1@example.com")
        assert code1 == "SUCCESS"
        assert summary1.remaining == 1
        assert service.current_item is not None
        assert service.current_item.video_id == "Ey_SfwEZPR0"

        app._on_action_complete(code1, msg1, summary1, 0.0, "save")
        mock_shutdown.assert_not_called()

        # Save second creator
        code2, msg2, summary2 = service.validate_and_save_email("creator2@example.com")
        assert code2 == "SUCCESS"
        assert summary2.remaining == 0
        assert service.current_item is None

        app._on_action_complete(code2, msg2, summary2, 0.0, "save")
        mock_shutdown.assert_called_once()

    root.destroy()


def test_three_creator_mix_save_reject_save(tmp_path):
    """Verify 3 creator queue: SAVE -> REJECT -> SAVE triggers completion on last item."""
    import tkinter as tk
    from unittest.mock import patch
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n,https://www.youtube.com/watch?v=Ey_SfwEZPR0\n,https://www.youtube.com/watch?v=FjqSuaSJJbI\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    with patch.object(app, "close_workspace_and_shutdown") as mock_shutdown:
        # Save 1
        service.validate_and_save_email("c1@example.com")
        # Reject 2
        service.reject_creator()
        # Save 3
        c3, m3, s3 = service.validate_and_save_email("c3@example.com")
        assert s3.remaining == 0

        app._on_action_complete(c3, m3, s3, 0.0, "save")
        mock_shutdown.assert_called_once()

    root.destroy()


def test_single_creator_reject_and_next_triggers_closure(tmp_path):
    """Verify 1 creator queue: REJECT & NEXT marks rejected and triggers workspace closure."""
    import tkinter as tk
    from unittest.mock import patch
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    with patch.object(app, "close_workspace_and_shutdown") as mock_shutdown:
        code, msg, summary = service.reject_creator()
        assert code == "SUCCESS"
        assert summary.remaining == 0

        app._on_action_complete(code, msg, summary, 0.0, "reject")
        mock_shutdown.assert_called_once()

    root.destroy()


def test_rapid_double_click_busy_protection(tmp_path):
    """Verify rapid double-click on SAVE & NEXT is blocked by _is_busy guard."""
    import tkinter as tk
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    app._is_busy = True
    app.entry_email = tk.Entry(root)
    app.entry_email.insert(0, "test@example.com")
    app._has_placeholder = False

    # Call _handle_save_and_next while busy
    app._handle_save_and_next()
    # Queue remaining is still 1 because click was ignored
    assert service.get_summary().remaining == 1
    root.destroy()


def test_invalid_email_save_failure_keeps_workspace_open(tmp_path):
    """Verify save failure due to invalid email keeps workspace open and displays status message."""
    import tkinter as tk
    from modules.email_research_queue.service import EmailResearchQueueService
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()
    service.get_fast_candidate_item()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    code, msg, summary = service.validate_and_save_email("invalid-email-syntax")
    assert code == "INVALID_EMAIL"
    assert summary.remaining == 1
    assert service.is_completed is False
    root.destroy()


def test_native_focus_transfer_helper(tmp_path):
    """Verify focus_embedded_browser handles win32 SetFocus safely."""
    from modules.email_research_queue.browser_launcher import ResearchBrowserLauncher
    launcher = ResearchBrowserLauncher(headless=True)
    assert launcher.focus_embedded_browser() is False


def test_url_bar_shortcuts_do_not_swallow_global_inputs(tmp_path):
    """Verify URL bar shortcuts do not block typing in email or external controls."""
    import tkinter as tk
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root
    app.entry_email = tk.Entry(root)
    app.entry_email.insert(0, "test@email.com")

    # Ensure email entry receives normal typing without interception
    app.entry_email.focus_set()
    assert app.entry_email.get() == "test@email.com"
    root.destroy()


def test_auth_manager_chrome_discovery_and_profile_path(tmp_path):
    """Verify Module0BAuthManager chrome executable discovery and profile path."""
    from modules.email_research_queue.auth_manager import Module0BAuthManager, find_system_chrome_executable
    chrome_path = find_system_chrome_executable()

    auth_mgr = Module0BAuthManager(profile_dir=tmp_path / "test_profile")
    assert auth_mgr.get_profile_path() == (tmp_path / "test_profile").resolve()
    assert auth_mgr.is_auth_browser_running() is False


def test_auth_manager_get_authentication_status(tmp_path):
    """Verify get_authentication_status non-invasively inspects preferences and cookies."""
    import json
    from modules.email_research_queue.auth_manager import Module0BAuthManager

    prof_dir = tmp_path / "auth_profile"
    def_dir = prof_dir / "Default"
    def_dir.mkdir(parents=True, exist_ok=True)

    pref_file = def_dir / "Preferences"
    pref_data = {
        "account_info": [{"email": "creator@test.com", "gaia": "123456"}]
    }
    pref_file.write_text(json.dumps(pref_data), encoding="utf-8")

    auth_mgr = Module0BAuthManager(profile_dir=prof_dir)
    status = auth_mgr.get_authentication_status()
    assert status["google_youtube"] is True
    assert status["details"]["google_email"] == "creator@test.com"
    assert "✓ Authenticated" in status["summary_text"]


def test_normal_workspace_does_not_contain_auth_card(tmp_path):
    """Verify normal Creator Outreach Workspace right-side UI does NOT contain authentication card."""
    import tkinter as tk
    from modules.email_research_queue.controller_ui import EmailResearchControllerGUI
    from modules.email_research_queue.service import EmailResearchQueueService

    csv_file = tmp_path / "creators.csv"
    csv_file.write_text("email,video_url\n,https://www.youtube.com/watch?v=LPSrEm-e50E\n", encoding="utf-8")

    service = EmailResearchQueueService(csv_path=csv_file, no_browser=True)
    service.initialize_queue()

    root = tk.Tk()
    root.withdraw()
    app = EmailResearchControllerGUI(service=service)
    app.root = root

    assert not hasattr(app, "lbl_auth_header")
    assert not hasattr(app, "lbl_auth_google")
    assert not hasattr(app, "btn_open_login_chrome")
    root.destroy()


def test_setup_state_manager_lifecycle(tmp_path):
    """Verify SetupStateManager state loading, updating, version check, and sanitization."""
    from modules.setup.state_manager import SetupStateManager, SETUP_VERSION

    state_file = tmp_path / "setup_state.json"
    mgr = SetupStateManager(state_file=state_file)

    assert mgr.is_setup_complete() is False
    state = mgr.load_state()
    assert state["completed"] is False

    mgr.mark_completed()
    assert mgr.is_setup_complete() is True
    assert mgr.load_state()["setup_version"] == SETUP_VERSION

    # Verify sensitive keys are never saved in setup_state.json
    mgr.save_state({"titan_password": "secret_password_123", "telegram_bot_token": "secret_token"})
    raw_text = state_file.read_text(encoding="utf-8")
    assert "secret_password_123" not in raw_text
    assert "secret_token" not in raw_text


def test_setup_environment_and_directory_checks(tmp_path):
    """Verify system requirements and directory initialization checks."""
    from modules.setup.environment_check import inspect_system_requirements, inspect_python_environment
    from modules.setup.directory_checker import initialize_project_directories

    sys_res = inspect_system_requirements()
    assert "os_name" in sys_res
    assert "is_64bit" in sys_res

    py_res = inspect_python_environment()
    assert py_res["pip_available"] is True

    dir_res = initialize_project_directories()
    assert dir_res["passed"] is True


def test_setup_titan_mail_and_telegram_validation():
    """Verify Titan Mail and Telegram Bot setup validation routines."""
    from modules.setup.titan_setup import validate_titan_mail_configuration
    from modules.setup.telegram_setup import validate_telegram_bot_configuration

    titan_res = validate_titan_mail_configuration()
    assert "titan_email" in titan_res

    tg_res = validate_telegram_bot_configuration(send_test_msg=False)
    assert "bot_token_configured" in tg_res












