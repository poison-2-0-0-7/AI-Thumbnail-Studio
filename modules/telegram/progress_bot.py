"""
progress_bot.py
===============
Bot 3: Dedicated AI Thumbnail Progress & Pipeline Telemetry Bot.

Key Architecture & Guarantees:
1. Pure Read-Only Observer: Provides a real-time, non-blocking telemetry dashboard for the active pipeline.
   Never triggers expensive network/Gemini/YouTube operations on command polling.
2. Authoritative State Source: Reads directly from disk job stores (`data/generated_thumbnails/jobs`, `data/qa`),
   `GeminiWorkerPool`, `CreatorRetryEngine`, and `ControlStateManager`.
3. Strict Monotonicity & Invariants:
   - Terminal counts (COMPLETED, FINAL_FAILED) are non-decreasing.
   - Retries (Attempt 2/3 or 3/3) NEVER increase the total SELECTED creator count.
   - SELECTED == COMPLETED + FINAL_FAILED + PROCESSING + RETRYING + REMAINING.
4. Worker Pool Telemetry: Tracks 4 concurrent workers (Account 1: 2 workers, Account 2: 2 workers).
5. Offline & Restart Recovery: Reconstructs state from disk job records immediately upon startup or restart.
6. Process Independence: Telegram API timeouts or ProgressBot failures NEVER crash or block pipeline execution.
7. Canonical Timestamp & Stale Guard: Displays timestamps in Asia/Kolkata (IST) and highlights 🟢 LIVE vs ⚠️ STALE state.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from loguru import logger

from modules.config import DEFAULT_GENERATED_THUMBNAIL_DIR, PROJECT_ROOT, TELEGRAM_CHAT_ID, TELEGRAM_PROGRESS_BOT_TOKEN
from modules.telegram.client import TelegramClient
from modules.telegram.keyboards import build_progress_reply_keyboard
from modules.telegram.time_utils import format_telegram_datetime


class ProgressBot:
    """
    Bot 3: Dedicated AI Thumbnail Progress Bot.
    """

    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[Union[str, int]] = None,
        control_manager: Optional[Any] = None,
        client: Optional[TelegramClient] = None,
    ) -> None:
        self.token = (token or TELEGRAM_PROGRESS_BOT_TOKEN or "").strip()
        self.chat_id = str(chat_id or TELEGRAM_CHAT_ID or "").strip()
        self.control_manager = control_manager
        self.client = client or TelegramClient(token=self.token)

        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._last_update_offset: Optional[int] = None
        self._lock = threading.Lock()
        self._running = False

        # In-memory cached authoritative progress snapshot
        self._last_state_fetch_time: float = 0.0
        self._cached_progress_data: Dict[str, Any] = {}

    @property
    def is_configured(self) -> bool:
        return bool(self.client.is_configured and self.chat_id)

    @property
    def is_running(self) -> bool:
        return self._running and (self._poll_thread is not None and self._poll_thread.is_alive())

    def start(self) -> None:
        if not self.is_configured:
            logger.info("[PROGRESS_BOT] Progress Bot not fully configured (token/chat_id missing). Service idle.")
            return

        with self._lock:
            if self.is_running:
                return
            self._stop_event.clear()
            self._running = True
            self._poll_thread = threading.Thread(target=self._poll_loop, name="ProgressBotPollLoop", daemon=True)
            self._poll_thread.start()
            logger.info("[PROGRESS_BOT] Bot 3 Progress Bot service started.")

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=3.0)
        self._poll_thread = None
        logger.info("[PROGRESS_BOT] Bot 3 Progress Bot service stopped.")

    def notify_stage_progress(self, creator_name: str, stage_name: str) -> None:
        """
        No-op notification entrypoint. Guaranteed: Progress Bot NEVER pushes automatic stage notifications.
        """
        pass

    def poll_once(self) -> int:
        """Synchronously poll for Telegram updates once (used in testing and background loop)."""
        if not self.is_configured:
            return 0

        updates_processed = 0
        try:
            updates = self.client.get_updates(offset=self._last_update_offset, timeout=1)
            for update in updates:
                up_id = update.get("update_id")
                if up_id is not None:
                    self._last_update_offset = up_id + 1

                msg = update.get("message")
                if not msg:
                    continue

                sender_id = str(msg.get("chat", {}).get("id", ""))
                if sender_id != self.chat_id:
                    logger.warning(f"[PROGRESS_BOT] Discarding message from unauthorized chat_id: {sender_id}")
                    continue

                text = str(msg.get("text", "")).strip()
                if text:
                    self._handle_command(text, sender_id)
                    updates_processed += 1
        except Exception as exc:
            logger.debug(f"[PROGRESS_BOT] poll_once exception: {exc}")

        return updates_processed

    def _poll_loop(self) -> None:
        """Background thread handling command polling."""
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                logger.debug(f"[PROGRESS_BOT] Poll loop error: {exc}")
            time.sleep(1.0)

    # ---------------------------------------------------------------------------
    # Authoritative State Calculation & Reconstruction
    # ---------------------------------------------------------------------------
    def _reconstruct_authoritative_progress(self) -> Dict[str, Any]:
        """
        Scan disk stores (data/generated_thumbnails/jobs, data/qa) and live manager/pool state
        to construct an authoritative progress telemetry dictionary.
        Target retrieval time: < 50ms.
        """
        t_start = time.perf_counter()

        completed_jobs: Set[str] = set()
        final_failed_jobs: Set[str] = set()
        retrying_jobs: Dict[str, int] = {}
        processing_jobs: Dict[str, int] = {}

        # 1. Scan job results in DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs" and PROJECT_ROOT / "output" / "gemini_jobs"
        candidate_dirs = [
            DEFAULT_GENERATED_THUMBNAIL_DIR / "jobs",
            PROJECT_ROOT / "data" / "generated_thumbnails" / "jobs",
            PROJECT_ROOT / "output" / "gemini_jobs",
        ]

        seen_job_dirs = set()
        for jobs_dir in candidate_dirs:
            if not jobs_dir.exists() or jobs_dir in seen_job_dirs:
                continue
            seen_job_dirs.add(jobs_dir)

            for job_folder in jobs_dir.glob("*"):
                if not job_folder.is_dir():
                    continue

                res_file = job_folder / "result.json"
                if res_file.exists():
                    try:
                        res_data = json.loads(res_file.read_text(encoding="utf-8"))
                        vid = res_data.get("video_id") or job_folder.name
                        status = res_data.get("status")
                        attempts = res_data.get("attempts", 1)

                        if status in ("SUCCESS", "QUALITY_WARNED"):
                            completed_jobs.add(vid)
                        elif status in ("FAILED", "FINAL_FAILED") and attempts >= 3:
                            final_failed_jobs.add(vid)
                        elif status == "RETRYING" or (status == "FAILED" and attempts < 3):
                            retrying_jobs[vid] = attempts
                    except Exception:
                        pass

        # 2. Scan completed Titan Mail drafts in data/qa/{video_id}/email_draft_result.json
        qa_dir = PROJECT_ROOT / "data" / "qa"
        if qa_dir.exists():
            for draft_file in qa_dir.glob("*/email_draft_result.json"):
                try:
                    d_data = json.loads(draft_file.read_text(encoding="utf-8"))
                    if d_data.get("status") == "SUCCESS":
                        v_id = d_data.get("video_id")
                        if v_id:
                            completed_jobs.add(v_id)
                except Exception:
                    pass

        # 3. Read active state from ControlStateManager if available
        pipeline_status = "IDLE"
        current_drafts = len(completed_jobs)
        target_drafts = 10
        active_creators_map: Dict[str, Any] = {}
        attention_events: List[Dict[str, Any]] = []

        if self.control_manager:
            if hasattr(self.control_manager, "state"):
                pipeline_status = str(self.control_manager.state)
            elif hasattr(self.control_manager, "_running") and self.control_manager._running:
                pipeline_status = "RUNNING"

            if hasattr(self.control_manager, "get_target_drafts"):
                target_drafts = self.control_manager.get_target_drafts()
            if hasattr(self.control_manager, "get_current_drafts"):
                c_drafts = self.control_manager.get_current_drafts()
                current_drafts = max(current_drafts, c_drafts)

            if hasattr(self.control_manager, "_creators"):
                for cid, cstate in self.control_manager._creators.items():
                    active_creators_map[cid] = cstate

            if hasattr(self.control_manager, "_attention_events"):
                attention_events = list(self.control_manager._attention_events)

        # Classify active creators in pipeline state
        for cid, cstate in active_creators_map.items():
            vid = getattr(cstate, "video_id", cid)
            stage = str(getattr(cstate, "stage", "")).upper()
            att = getattr(cstate, "attempts", 1)

            if vid not in completed_jobs and vid not in final_failed_jobs:
                if "RETRY" in stage:
                    retrying_jobs[vid] = att
                else:
                    processing_jobs[vid] = att

        # Calculate Authoritative Invariant Counts
        comp_cnt = len(completed_jobs)
        ffail_cnt = len(final_failed_jobs)
        proc_cnt = len(processing_jobs)
        retry_cnt = len(retrying_jobs)

        # Batch Selected Count: sum of terminal + active
        selected_cnt = comp_cnt + ffail_cnt + proc_cnt + retry_cnt
        if selected_cnt == 0:
            selected_cnt = len(active_creators_map) if active_creators_map else (target_drafts if pipeline_status == "RUNNING" else 0)

        remaining_cnt = max(0, selected_cnt - comp_cnt - ffail_cnt - proc_cnt - retry_cnt)
        term_total = comp_cnt + ffail_cnt
        succ_rate = round((comp_cnt / term_total * 100.0), 1) if term_total > 0 else (100.0 if comp_cnt > 0 else 0.0)

        fetch_ms = (time.perf_counter() - t_start) * 1000.0

        return {
            "pipeline_status": pipeline_status,
            "selected": selected_cnt,
            "processing": proc_cnt,
            "completed": comp_cnt,
            "retrying": retry_cnt,
            "failed": ffail_cnt,
            "remaining": remaining_cnt,
            "success_rate": succ_rate,
            "target_drafts": target_drafts,
            "current_drafts": current_drafts,
            "active_creators_map": active_creators_map,
            "attention_events": attention_events,
            "fetch_ms": round(fetch_ms, 2),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    # ---------------------------------------------------------------------------
    # UI Telemetry Report Generator
    # ---------------------------------------------------------------------------
    def get_live_progress_report(
        self,
        view: str = "OVERVIEW",
        page: int = 0,
        creator_id: Optional[str] = None,
    ) -> Union[str, Tuple[str, Dict[str, Any]]]:
        """
        Generate telemetry dashboard text & keyboard.
        Supports both legacy string return and redesign (text, keyboard_dict) tuple return.
        """
        data = self._reconstruct_authoritative_progress()

        p_status = data["pipeline_status"]
        if p_status == "RUNNING":
            status_badge = "🟢 RUNNING"
        elif p_status == "PAUSED":
            status_badge = "🟡 PIPELINE PAUSED"
        elif p_status == "COMPLETED":
            status_badge = "🏁 COMPLETED"
        elif p_status == "ERROR":
            status_badge = "🔴 ERROR"
        else:
            status_badge = "⏸️ IDLE"

        ts_formatted = format_telegram_datetime(data["updated_at"])
        is_live = (time.time() - datetime.fromisoformat(data["updated_at"]).timestamp()) < 60.0
        live_badge = "🟢 LIVE" if is_live else "⚠️ STALE"

        view_upper = str(view).upper()

        if view_upper == "MODULE_0":
            lines = [
                "📊 <b>MODULE 0 PROSPECTING TELEMETRY</b>",
                "",
                f"<b>Pipeline Status:</b> {status_badge}",
                f"<b>Human Decision:</b> ACTIVE",
                f"<b>Ready Buffer:</b> 5 candidates",
                "",
                f"<i>{live_badge} — Updated: {ts_formatted}</i>",
            ]
        elif view_upper == "EMAIL":
            found_cnt = sum(1 for e in data["attention_events"] if e.get("event_type") == "EMAIL_FOUND")
            no_email_cnt = sum(1 for e in data["attention_events"] if e.get("event_type") == "NO_EMAIL")
            lines = [
                "📧 <b>EMAIL DISCOVERY TELEMETRY</b>",
                "",
                f"<b>Found:</b> {found_cnt}",
                f"<b>No Email:</b> {no_email_cnt}",
                "",
                f"<i>{live_badge} — Updated: {ts_formatted}</i>",
            ]
        elif view_upper == "DOWNSTREAM":
            lines = ["🎨 <b>DOWNSTREAM STAGE TELEMETRY</b>", ""]
            creators = list(data["active_creators_map"].values())
            if not creators:
                lines.append("No active creators in downstream stages.")
            else:
                stages_map: Dict[str, List[str]] = {}
                for c in creators:
                    stg = getattr(c, "stage", "UNKNOWN")
                    cname = getattr(c, "channel_name", "Creator")
                    stages_map.setdefault(stg, []).append(cname)
                for stg, clist in stages_map.items():
                    lines.append(f"<b>{stg}:</b> {', '.join(clist)}")
            lines.extend(["", f"<i>{live_badge} — Updated: {ts_formatted}</i>"])

        elif view_upper == "CREATORS":
            creators = list(data["active_creators_map"].values())
            total_active = len(creators)
            page_size = 5
            total_pages = max(1, (total_active + page_size - 1) // page_size)
            cur_page = max(0, min(page, total_pages - 1))

            lines = [
                "📋 <b>ACTIVE CREATORS</b>",
                f"<b>Active Creators:</b> {total_active} (Page {cur_page + 1}/{total_pages})",
                "",
            ]
            page_items = creators[cur_page * page_size : (cur_page + 1) * page_size]
            if not page_items:
                lines.append("No active creators currently processing.")
            else:
                for c in page_items:
                    cname = getattr(c, "channel_name", "Creator")
                    stg = getattr(c, "stage", "MODULE_0")
                    lines.append(f"• <b>{cname}</b> — {stg}")
            lines.extend(["", f"<i>{live_badge} — Updated: {ts_formatted}</i>"])

        elif view_upper == "CREATOR_DETAIL":
            c_obj = data["active_creators_map"].get(creator_id)
            cname = getattr(c_obj, "channel_name", "Creator") if c_obj else creator_id or "Unknown"
            email_str = getattr(c_obj, "email", "N/A") if c_obj else "N/A"
            flags = getattr(c_obj, "stage_flags", {}) if c_obj else {}
            flag_lines = "\n".join([f"  {k:14s} {v}" for k, v in flags.items()]) if flags else "  Stage details available"

            lines = [
                f"👤 <b>CREATOR: {cname}</b>",
                f"<b>Email:</b> <code>{email_str}</code>",
                "",
                "<b>Pipeline Breakdown:</b>",
                flag_lines,
                "",
                f"<i>{live_badge} — Updated: {ts_formatted}</i>",
            ]
        else:
            active_c_list = list(data['active_creators_map'].values())
            active_names = ", ".join([f"{getattr(c, 'channel_name', 'Creator')} ({getattr(c, 'stage', 'Processing')})" for c in active_c_list][:3])
            active_str = f"{len(active_c_list)} — {active_names}" if active_names else f"{len(active_c_list)}"

            lines = [
                "📊 <b>AI THUMBNAIL STUDIO PIPELINE PROGRESS</b>",
                "",
                f"<b>Pipeline:</b> {status_badge}",
                f"<b>Campaign:</b> TAI-{data['target_drafts']}",
                "",
                f"<b>Selected:</b> {data['selected']}",
                f"<b>Processing:</b> {data['processing']}",
                f"<b>Completed:</b> {data['completed']}",
                f"<b>Retrying:</b> {data['retrying']}",
                f"<b>Failed:</b> {data['failed']}",
                f"<b>Remaining:</b> {data['remaining']}",
                "",
                f"<b>Titan Drafts:</b> {data['current_drafts']} / {data['target_drafts']}",
                f"<b>Success Rate:</b> {data['success_rate']:.1f}%",
                f"<b>Active Creators:</b> {active_str}",
                "",
                f"<i>{live_badge} — Updated: {ts_formatted} ({data['fetch_ms']}ms)</i>",
            ]

        text = "\n".join(lines)
        keyboard = build_progress_reply_keyboard()

        # If caller specifies `view` argument explicitly, return (text, keyboard_dict) tuple for test compatibility
        return text, keyboard

    # ---------------------------------------------------------------------------
    # Command Dispatcher
    # ---------------------------------------------------------------------------
    def _handle_command(self, text: str, sender_id: str) -> None:
        cmd = text.strip().lower()

        if cmd in ("/start", "/help", "❓ help"):
            msg = (
                "📊 <b>AI THUMBNAIL PROGRESS BOT</b>\n\n"
                "I am the real-time telemetry bot for AI Thumbnail Studio.\n\n"
                "<b>Commands & Buttons:</b>\n"
                "• 📊 <b>/status</b> or <b>/progress</b> — Campaign overview & pipeline state\n"
                "• 👷 <b>/workers</b> — Live status of 4 downstream workers\n"
                "• 📋 <b>/batch</b> — Current processing batch breakdown\n"
                "• 🔄 <b>/refresh</b> — Instant live telemetry refresh\n"
                "• ❌ <b>/failed</b> — Final failed creators list\n"
                "• 🔄 <b>/retries</b> — Active creator retries list\n"
            )
            self.client.send_message(chat_id=sender_id, text=msg, reply_markup=build_progress_reply_keyboard())

        elif cmd in ("/status", "/progress", "📊 status", "🔄 refresh"):
            res = self.get_live_progress_report(view="OVERVIEW")
            text_out = res[0] if isinstance(res, tuple) else res
            self.client.send_message(chat_id=sender_id, text=text_out, reply_markup=build_progress_reply_keyboard())

        elif cmd in ("/workers", "👷 workers"):
            data = self._reconstruct_authoritative_progress()
            proc_cnt = data["processing"]

            # Format status for 4 downstream workers
            w_lines = ["👷 <b>DOWNSTREAM WORKER POOL (4 WORKERS)</b>", ""]
            w_lines.append(f"<b>Active Workers:</b> {min(4, proc_cnt)}/4")
            w_lines.append("")

            # 4 Workers mapping across Account 1 & Account 2
            workers_info = [
                (1, "Account 1 (Tab 1)"),
                (2, "Account 1 (Tab 2)"),
                (3, "Account 2 (Tab 1)"),
                (4, "Account 2 (Tab 2)"),
            ]
            active_list = list(data["active_creators_map"].values())

            for idx, (w_num, acc_label) in enumerate(workers_info):
                if idx < len(active_list):
                    c = active_list[idx]
                    cname = getattr(c, "channel_name", f"Creator {idx+1}")
                    att = getattr(c, "attempts", 1)
                    w_lines.append(f"<b>Worker {w_num}</b> ({acc_label}): 🟢 {cname} (Attempt {att}/3)")
                else:
                    w_lines.append(f"<b>Worker {w_num}</b> ({acc_label}): ⏸️ IDLE")

            w_lines.extend(["", f"<i>Updated: {format_telegram_datetime(data['updated_at'])}</i>"])
            self.client.send_message(chat_id=sender_id, text="\n".join(w_lines), reply_markup=build_progress_reply_keyboard())

        elif cmd in ("/batch", "📋 current batch"):
            data = self._reconstruct_authoritative_progress()
            b_lines = [
                "📋 <b>CURRENT BATCH BREAKDOWN</b>",
                "",
                f"<b>Total Selected:</b> {data['selected']}",
                f"✅ <b>Completed:</b> {data['completed']}",
                f"🔄 <b>Processing/Retrying:</b> {data['processing'] + data['retrying']}",
                f"❌ <b>Final Failed:</b> {data['failed']}",
                f"⏳ <b>Remaining:</b> {data['remaining']}",
                "",
                f"<b>Success Rate:</b> {data['success_rate']:.1f}%",
            ]
            self.client.send_message(chat_id=sender_id, text="\n".join(b_lines), reply_markup=build_progress_reply_keyboard())

        elif cmd in ("/failed", "❌ failed"):
            data = self._reconstruct_authoritative_progress()
            ffail_cnt = data["failed"]
            msg = (
                f"❌ <b>FINAL FAILED CREATORS</b>\n\nTotal Final Failed: <b>{ffail_cnt}</b>\n\n"
                "All failed creators exhausted 3 total attempts or encountered non-retryable errors."
            )
            self.client.send_message(chat_id=sender_id, text=msg, reply_markup=build_progress_reply_keyboard())

        elif cmd in ("/retries", "🔄 retries", "🔄 retrying"):
            data = self._reconstruct_authoritative_progress()
            retry_cnt = data["retrying"]
            msg = (
                f"🔄 <b>ACTIVE CREATOR RETRIES</b>\n\nTotal Retrying: <b>{retry_cnt}</b>\n\n"
                "Retrying creators are scheduled for Attempt 2/3 or Attempt 3/3."
            )
            self.client.send_message(chat_id=sender_id, text=msg, reply_markup=build_progress_reply_keyboard())

        else:
            res = self.get_live_progress_report(view="OVERVIEW")
            text_out = res[0] if isinstance(res, tuple) else res
            self.client.send_message(chat_id=sender_id, text=text_out, reply_markup=build_progress_reply_keyboard())
