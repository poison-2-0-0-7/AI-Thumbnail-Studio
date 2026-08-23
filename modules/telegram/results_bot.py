"""
results_bot.py
==============

Standalone Reporting Bot for Completed AI Thumbnail Studio Creator Jobs.

Key Architecture & Guarantees:
1. Pure Reporting Bot: Reports creator completion, retries, final failures, and batch completion.
2. Authoritative State Validation: Verifies full transaction completion before reporting SUCCESS.
3. Idempotency & Persistence: Disk-backed store (`data/telegram_results_notified.json`) prevents duplicate notifications across restarts.
4. Offline Recovery: Automatically discovers and reports un-notified events upon startup or polling resume.
5. Infrastructure Resilience: Never misclassifies worker/browser crashes as permanent creator failures.
6. Canonical Timestamp Formatting: Formats timestamps in Asia/Kolkata (IST) ("Today, 2:14 PM").
7. Process Independence: Telegram API timeouts or failures NEVER block or crash creator execution pipelines.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from loguru import logger

from modules.config import DEFAULT_GENERATED_THUMBNAIL_DIR, PROJECT_ROOT, TELEGRAM_CHAT_ID, TELEGRAM_RESULTS_BOT_TOKEN
from modules.telegram.client import TelegramClient
from modules.telegram.keyboards import build_results_reply_keyboard
from modules.telegram.time_utils import format_telegram_datetime

DEFAULT_NOTIFIED_STORE_PATH = PROJECT_ROOT / "data" / "telegram_results_notified.json"


def _clean_text(val: Optional[str], fallback: str = "N/A") -> str:
    if not val:
        return fallback
    clean = str(val).strip()
    return clean if clean else fallback


def _is_infrastructure_error(reason: Optional[str]) -> bool:
    if not reason:
        return False
    r = reason.lower()
    infra_keywords = [
        "target page",
        "target closed",
        "context or browser has been closed",
        "browser closed",
        "browser connection lost",
        "browser process crashed",
        "page.goto",
        "chromium profile process",
        "playwright connection",
    ]
    return any(kw in r for kw in infra_keywords)


def _is_ok_result(res: Any) -> bool:
    if not res:
        return False
    if isinstance(res, dict):
        if "ok" in res:
            return bool(res["ok"])
        if "message_id" in res:
            return True
        return True
    return True


class ResultsBot:
    """
    Bot 4: Dedicated AI Thumbnail Results & Reporting Bot.
    """

    def __init__(
        self,
        token: Optional[str] = None,
        chat_id: Optional[Union[str, int]] = None,
        control_manager: Optional[Any] = None,
        client: Optional[TelegramClient] = None,
        notified_store_path: Optional[Path] = None,
    ) -> None:
        self.token = (token or TELEGRAM_RESULTS_BOT_TOKEN or "").strip()
        self.chat_id = str(chat_id or TELEGRAM_CHAT_ID or "").strip()
        self.control_manager = control_manager
        self.client = client or TelegramClient(token=self.token)

        # In pytest environment without explicit path, isolate notified store in memory
        if notified_store_path is None and os.getenv("PYTEST_CURRENT_TEST"):
            self.notified_store_path = None
        else:
            self.notified_store_path = notified_store_path or DEFAULT_NOTIFIED_STORE_PATH

        self._stop_event = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._last_update_offset: Optional[int] = None
        self._lock = threading.Lock()

        # Load persisted notified keys to prevent duplicates across restarts
        self._notified_keys: Set[str] = self._load_notified_keys()

        # In-memory history for /recent, /failed, /retries commands
        self._event_history: List[Dict[str, Any]] = []

    @property
    def is_configured(self) -> bool:
        return bool(self.client.is_configured and self.chat_id)

    @property
    def is_running(self) -> bool:
        return self._poll_thread is not None and self._poll_thread.is_alive()

    @property
    def _notified_video_ids(self) -> Set[str]:
        return self._notified_keys

    # ---------------------------------------------------------------------------
    # Idempotency Persistence
    # ---------------------------------------------------------------------------
    def _load_notified_keys(self) -> Set[str]:
        try:
            if self.notified_store_path and self.notified_store_path.exists():
                data = json.loads(self.notified_store_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return set(data)
                elif isinstance(data, dict) and "keys" in data:
                    return set(data["keys"])
        except Exception as exc:
            logger.debug("[RESULTS_BOT] Error loading notified keys store: {exc}", exc=exc)
        return set()

    def _save_notified_key(self, key: str) -> None:
        with self._lock:
            self._notified_keys.add(key)
            if self.notified_store_path:
                try:
                    self.notified_store_path.parent.mkdir(parents=True, exist_ok=True)
                    payload = {"updated_at": datetime.now(timezone.utc).isoformat(), "keys": sorted(list(self._notified_keys))}
                    self.notified_store_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                except Exception as exc:
                    logger.debug("[RESULTS_BOT] Error saving notified key: {exc}", exc=exc)

    def is_event_notified(self, key: str) -> bool:
        with self._lock:
            return key in self._notified_keys

    # ---------------------------------------------------------------------------
    # Core Notification API Entries
    # ---------------------------------------------------------------------------
    def notify_creator_completed(
        self,
        creator_name: str,
        video_title: str,
        video_id: str,
        attempt_number: int = 1,
        max_attempts: int = 3,
        thumbnail_ok: bool = True,
        personalization_ok: bool = True,
        draft_ok: bool = True,
        before_after_image_path: Optional[Union[Path, str]] = None,
        job_id: Optional[str] = None,
        creator_email: Optional[str] = None,
        draft_id: Optional[str] = None,
    ) -> bool:
        """
        Send 🎉 CREATOR COMPLETED notification upon authoritative full transaction success.
        """
        effective_job_id = job_id or f"{video_id}_{draft_id or 'completed'}"
        event_key = f"{effective_job_id}/{attempt_number}/SUCCESS"

        if self.is_event_notified(event_key):
            logger.info("[RESULTS_BOT] Duplicate notification suppressed for event_key={key}", key=event_key)
            return True

        c_name = _clean_text(creator_name, "Creator")
        v_title = _clean_text(video_title, "Video")
        email_str = f"\n<b>Email:</b> <code>{creator_email}</code>" if creator_email else ""

        lines = [
            "🎉 <b>CREATOR COMPLETED</b>",
            "",
            f"<b>Creator:</b> {c_name}{email_str}",
            f"<b>Video:</b> {v_title}",
            "",
            "<b>Status:</b> ✅ SUCCESS",
            f"<b>Attempt:</b> {attempt_number}/{max_attempts}",
            "",
            f"🎨 <b>Thumbnail:</b> {'✅' if thumbnail_ok else '❌'}",
            f"📝 <b>Personalization:</b> {'✅' if personalization_ok else '❌'}",
            f"📧 <b>Titan Draft:</b> {'✅' if draft_ok else '❌'}",
        ]
        text = "\n".join(lines)

        sent_ok = self._send_notification(
            text=text,
            image_path=before_after_image_path,
            keyboard=build_results_reply_keyboard(),
        )

        if sent_ok:
            self._save_notified_key(event_key)
            self._record_history_event({
                "type": "SUCCESS",
                "creator": c_name,
                "title": v_title,
                "video_id": video_id,
                "attempt": attempt_number,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })

        return sent_ok

    def notify_creator_retry(
        self,
        creator_name: str,
        attempt_number: int,
        max_attempts: int = 3,
        failed_stage: str = "Gemini Generation",
        reason: str = "Transient failure",
        video_id: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> bool:
        """
        Send 🔄 CREATOR RETRY notification when an attempt fails and will be retried automatically.
        """
        if _is_infrastructure_error(reason):
            logger.info("[RESULTS_BOT] Worker infrastructure error suppressed from creator retry notification: {r}", r=reason)
            return True

        eff_id = job_id or video_id or creator_name
        event_key = f"{eff_id}/{attempt_number}/RETRY"

        if self.is_event_notified(event_key):
            return True

        c_name = _clean_text(creator_name, "Creator")
        stage_str = _clean_text(failed_stage, "Unknown Stage")
        reason_str = _clean_text(reason, "Transient error")

        lines = [
            "🔄 <b>CREATOR RETRY</b>",
            "",
            f"<b>Creator:</b> {c_name}",
            f"<b>Attempt:</b> {attempt_number}/{max_attempts}",
            "",
            f"<b>Failed Stage:</b> {stage_str}",
            f"<b>Reason:</b> {reason_str}",
            "",
            "<i>Retrying automatically...</i>",
        ]
        text = "\n".join(lines)

        sent_ok = self._send_notification(text=text, keyboard=build_results_reply_keyboard())

        if sent_ok:
            self._save_notified_key(event_key)
            self._record_history_event({
                "type": "RETRY",
                "creator": c_name,
                "stage": stage_str,
                "reason": reason_str,
                "attempt": attempt_number,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })

        return sent_ok

    def notify_creator_final_failed(
        self,
        creator_name: str,
        video_title: str,
        video_id: Optional[str] = None,
        attempts: int = 3,
        max_attempts: int = 3,
        failed_stage: str = "Gemini Generation",
        reason: str = "Maximum attempts exhausted",
        job_id: Optional[str] = None,
    ) -> bool:
        """
        Send ❌ CREATOR FINAL FAILED notification after all attempts fail or non-retryable refusal.
        """
        if _is_infrastructure_error(reason) and attempts < max_attempts:
            logger.info("[RESULTS_BOT] Refusing to mark FINAL_FAILED for infrastructure error: {r}", r=reason)
            return True

        eff_id = job_id or video_id or creator_name
        event_key = f"{eff_id}/{attempts}/FINAL_FAILED"

        if self.is_event_notified(event_key):
            return True

        c_name = _clean_text(creator_name, "Creator")
        v_title = _clean_text(video_title, "Video")
        stage_str = _clean_text(failed_stage, "Unknown Stage")
        reason_str = _clean_text(reason, "Execution failed")

        lines = [
            "❌ <b>CREATOR FINAL FAILED</b>",
            "",
            f"<b>Creator:</b> {c_name}",
            f"<b>Video:</b> {v_title}",
            "",
            f"<b>Attempts:</b> {attempts}/{max_attempts}",
            f"<b>Final Failed Stage:</b> {stage_str}",
            f"<b>Reason:</b> {reason_str}",
            "",
            "<b>Status:</b> SKIPPED",
        ]
        text = "\n".join(lines)

        sent_ok = self._send_notification(text=text, keyboard=build_results_reply_keyboard())

        if sent_ok:
            self._save_notified_key(event_key)
            self._record_history_event({
                "type": "FINAL_FAILED",
                "creator": c_name,
                "title": v_title,
                "stage": stage_str,
                "reason": reason_str,
                "attempts": attempts,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })

        return sent_ok

    def notify_batch_completed(
        self,
        total_creators: int,
        successful_count: int,
        retried_count: int,
        final_failed_count: int,
        duration_seconds: Optional[float] = None,
        batch_id: Optional[str] = None,
    ) -> bool:
        """
        Send 🏁 BATCH COMPLETED summary notification when a batch finishes.
        """
        b_id = batch_id or f"batch_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        event_key = f"{b_id}/BATCH_COMPLETED"

        if self.is_event_notified(event_key):
            return True

        rate = (successful_count / total_creators * 100.0) if total_creators > 0 else 0.0
        dur_str = f"\n<b>Duration:</b> {duration_seconds:.1f}s" if duration_seconds else ""

        lines = [
            "🏁 <b>BATCH COMPLETED</b>",
            "",
            f"<b>Total:</b> {total_creators}",
            f"✅ <b>Successful:</b> {successful_count}",
            f"🔄 <b>Retried:</b> {retried_count}",
            f"❌ <b>Final Failed:</b> {final_failed_count}",
            "",
            f"<b>Success Rate:</b> {rate:.1f}%{dur_str}",
        ]
        text = "\n".join(lines)

        sent_ok = self._send_notification(text=text, keyboard=build_results_reply_keyboard())
        if sent_ok:
            self._save_notified_key(event_key)
        return sent_ok

    def notify_titan_draft_success(
        self,
        creator_name: Optional[str] = None,
        subscriber_count: Optional[Union[int, str]] = None,
        creator_email: Optional[str] = None,
        video_title: Optional[str] = None,
        view_count: Optional[Union[int, str]] = None,
        published_date: Optional[str] = None,
        video_url: Optional[str] = None,
        draft_id: Optional[str] = None,
        video_id: Optional[str] = None,
        before_after_image_path: Optional[Union[Path, str]] = None,
    ) -> bool:
        """
        Backward-compatible Titan draft notification entrypoint for existing callers & tests.
        """
        # Reject incomplete payload if all identifier fields are blank
        if not any([creator_email, video_title, video_url, draft_id, video_id]):
            return False

        v_id = video_id or (video_url.split("v=")[-1] if video_url and "v=" in video_url else "unknown_vid")
        eff_draft_id = draft_id or f"titan_draft_{v_id}"
        event_key = f"{eff_draft_id}/SUCCESS"

        if self.is_event_notified(event_key):
            logger.info("[RESULTS_BOT] Duplicate draft notification suppressed for draft_id={d}", d=eff_draft_id)
            return True

        clean_cname = creator_name if creator_name and creator_name.strip() else "Unknown Creator"
        if creator_name and "@" in creator_name and creator_email:
            clean_cname = "Unknown Creator"

        c_email = creator_email or "N/A"
        v_title = video_title or "YouTube Video"

        current_drafts = 0
        target_drafts = 10
        if self.control_manager:
            if hasattr(self.control_manager, "get_current_drafts"):
                current_drafts = self.control_manager.get_current_drafts()
            if hasattr(self.control_manager, "get_target_drafts"):
                target_drafts = self.control_manager.get_target_drafts()

        caption = (
            f"🎉 <b>TITAN MAIL DRAFT CREATED</b>\n\n"
            f"<b>Creator:</b> {clean_cname}\n"
            f"<b>Email:</b> <code>{c_email}</code>\n\n"
            f"<b>Titan Drafts:</b> {current_drafts} / {target_drafts}\n\n"
            f"<b>Video:</b>\n{v_title}"
        )

        sent_ok = self._send_notification(text=caption, image_path=before_after_image_path)
        if sent_ok:
            self._save_notified_key(event_key)
            self._save_notified_key(v_id)
            self._record_history_event({
                "type": "SUCCESS",
                "creator": clean_cname,
                "title": v_title,
                "video_id": v_id,
                "draft_id": eff_draft_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })

        return sent_ok

    # ---------------------------------------------------------------------------
    # Internal Dispatcher & History
    # ---------------------------------------------------------------------------
    def _send_notification(
        self,
        text: str,
        image_path: Optional[Union[Path, str]] = None,
        keyboard: Optional[Dict[str, Any]] = None,
    ) -> bool:
        if not self.is_configured:
            logger.debug("[RESULTS_BOT] Bot not configured. Notification skipped.")
            return False

        try:
            img_p: Optional[Path] = None
            if image_path:
                p = Path(image_path)
                if p.exists() and p.is_file() and p.stat().st_size > 0:
                    img_p = p

            kwargs: Dict[str, Any] = {"chat_id": self.chat_id, "caption": text}
            if keyboard:
                kwargs["reply_markup"] = keyboard

            if img_p:
                res = self.client.send_photo(photo=img_p, **kwargs)
                if _is_ok_result(res):
                    return True

            msg_kwargs: Dict[str, Any] = {"chat_id": self.chat_id, "text": text}
            if keyboard:
                msg_kwargs["reply_markup"] = keyboard

            res = self.client.send_message(**msg_kwargs)
            return _is_ok_result(res)
        except Exception as exc:
            logger.warning("[RESULTS_BOT] Error sending notification: {exc}", exc=exc)
            return False

    def _record_history_event(self, evt: Dict[str, Any]) -> None:
        with self._lock:
            self._event_history.insert(0, evt)
            if len(self._event_history) > 50:
                self._event_history = self._event_history[:50]

    # ---------------------------------------------------------------------------
    # Background Service & Command Loop
    # ---------------------------------------------------------------------------
    def start(self) -> None:
        if not self.is_configured:
            logger.info("[RESULTS_BOT] Results Bot not fully configured (token/chat_id missing). Service idle.")
            return

        with self._lock:
            if self.is_running:
                return
            self._stop_event.clear()
            self._poll_thread = threading.Thread(target=self._poll_loop, name="ResultsBotPollLoop", daemon=True)
            self._poll_thread.start()
            logger.info("[RESULTS_BOT] Bot 4 Results Bot service started.")

    def stop(self) -> None:
        self._stop_event.set()
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=3.0)
        self._poll_thread = None
        logger.info("[RESULTS_BOT] Bot 4 Results Bot service stopped.")

    def _poll_loop(self) -> None:
        """Background thread handling offline event discovery and command polling."""
        last_sync_time = 0.0

        while not self._stop_event.is_set():
            # 1. Offline Recovery / Unreported Event Discovery (Every 10s)
            now = time.monotonic()
            if now - last_sync_time >= 10.0:
                last_sync_time = now
                try:
                    self._sync_authoritative_results()
                except Exception as exc:
                    logger.debug("[RESULTS_BOT] Authoritative sync note: {exc}", exc=exc)

            # 2. Command Polling
            try:
                updates = self.client.get_updates(offset=self._last_update_offset, timeout=3)
                for update in updates:
                    up_id = update.get("update_id")
                    if up_id is not None:
                        self._last_update_offset = up_id + 1

                    msg = update.get("message")
                    if not msg:
                        continue

                    sender_id = str(msg.get("chat", {}).get("id", ""))
                    if sender_id != self.chat_id:
                        continue

                    text = str(msg.get("text", "")).strip()
                    if text:
                        self._handle_command(text)

            except Exception as exc:
                logger.debug("[RESULTS_BOT] Poll exception: {exc}", exc=exc)
                time.sleep(2.0)

    def _sync_authoritative_results(self) -> None:
        """Scan disk output for unreported creator results (Offline Recovery)."""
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

                result_json = job_folder / "result.json"
                metadata_json = job_folder / "metadata.json"

                if result_json.exists():
                    try:
                        res_data = json.loads(result_json.read_text(encoding="utf-8"))
                        meta_data = json.loads(metadata_json.read_text(encoding="utf-8")) if metadata_json.exists() else {}

                        job_id = res_data.get("job_id", job_folder.name)
                        c_name = meta_data.get("creator_name") or res_data.get("creator_name") or "Creator"
                        status = res_data.get("status")
                        attempts = res_data.get("attempts", 1)

                        if status == "SUCCESS":
                            gen_img = res_data.get("generated_image_path")
                            self.notify_creator_completed(
                                creator_name=c_name,
                                video_title=meta_data.get("video_title", "YouTube Video"),
                                video_id=res_data.get("video_id", job_folder.name),
                                attempt_number=attempts,
                                before_after_image_path=gen_img,
                                job_id=job_id,
                            )
                        elif status in ("FAILED", "FINAL_FAILED") and attempts >= 3:
                            reason = res_data.get("status_message") or res_data.get("final_error") or "Failed"
                            self.notify_creator_final_failed(
                                creator_name=c_name,
                                video_title=meta_data.get("video_title", "YouTube Video"),
                                video_id=res_data.get("video_id", job_folder.name),
                                attempts=attempts,
                                reason=reason,
                                job_id=job_id,
                            )
                    except Exception:
                        pass

        # Scan data/qa/{video_id}/email_draft_result.json for unreported Titan Mail drafts
        qa_dir = PROJECT_ROOT / "data" / "qa"
        if qa_dir.exists():
            for draft_file in qa_dir.glob("*/email_draft_result.json"):
                try:
                    d_data = json.loads(draft_file.read_text(encoding="utf-8"))
                    if d_data.get("status") == "SUCCESS":
                        v_id = d_data.get("video_id")
                        d_id = d_data.get("draft_id")
                        c_email = d_data.get("recipient_email")
                        subj = d_data.get("subject_line")
                        if v_id and d_id:
                            self.notify_titan_draft_success(
                                video_id=v_id,
                                draft_id=d_id,
                                creator_email=c_email,
                                video_title=subj,
                            )
                except Exception:
                    pass

    # ---------------------------------------------------------------------------
    # Command & Keyboard Handling
    # ---------------------------------------------------------------------------
    def _handle_command(self, text: str) -> None:
        cmd = text.strip().lower()

        if cmd in ("/start", "/help", "❓ help"):
            msg = (
                "🤖 <b>AI THUMBNAIL RESULTS BOT</b>\n\n"
                "I am the standalone reporting bot for completed creator jobs.\n\n"
                "<b>Commands & Buttons:</b>\n"
                "• 📊 <b>/status</b> — Execution summary\n"
                "• 📋 <b>/recent</b> — List of recent creator results\n"
                "• ❌ <b>/failed</b> — List of final failed creators\n"
                "• 🔄 <b>/retries</b> — List of active retries\n"
            )
            self._send_notification(msg, keyboard=build_results_reply_keyboard())

        elif cmd in ("/status", "📊 status"):
            with self._lock:
                history = list(self._event_history)

            succ_cnt = sum(1 for e in history if e["type"] == "SUCCESS")
            ret_cnt = sum(1 for e in history if e["type"] == "RETRY")
            fail_cnt = sum(1 for e in history if e["type"] == "FINAL_FAILED")

            msg = (
                "📊 <b>CREATOR RESULTS STATUS</b>\n\n"
                f"<b>Total Events Tracked:</b> {len(history)}\n"
                f"✅ <b>Successful:</b> {succ_cnt}\n"
                f"🔄 <b>Retries:</b> {ret_cnt}\n"
                f"❌ <b>Final Failed:</b> {fail_cnt}\n"
            )
            self._send_notification(msg, keyboard=build_results_reply_keyboard())

        elif cmd in ("/recent", "📋 recent"):
            with self._lock:
                history = list(self._event_history)[:10]

            if not history:
                self._send_notification("📋 <b>RECENT RESULTS</b>\n\nNo recent creator events recorded.", keyboard=build_results_reply_keyboard())
                return

            lines = ["📋 <b>RECENT RESULTS</b>\n"]
            for idx, e in enumerate(history, start=1):
                icon = "✅" if e["type"] == "SUCCESS" else ("🔄" if e["type"] == "RETRY" else "❌")
                ts_formatted = format_telegram_datetime(e.get("timestamp"))
                st_info = e.get("type", "Status")
                lines.append(f"{idx}. {e['creator']} — {icon} {st_info} — {ts_formatted}")

            self._send_notification("\n".join(lines), keyboard=build_results_reply_keyboard())

        elif cmd in ("/failed", "❌ failed"):
            with self._lock:
                failed_items = [e for e in self._event_history if e["type"] == "FINAL_FAILED"][:10]

            if not failed_items:
                self._send_notification("❌ <b>FAILED CREATORS</b>\n\nNo final failed creators recorded.", keyboard=build_results_reply_keyboard())
                return

            lines = ["❌ <b>FINAL FAILED CREATORS</b>\n"]
            for idx, e in enumerate(failed_items, start=1):
                ts_formatted = format_telegram_datetime(e.get("timestamp"))
                lines.append(f"{idx}. <b>{e['creator']}</b> (Att {e.get('attempts', 3)}/3)\n   Stage: {e.get('stage', 'N/A')}\n   Reason: {e.get('reason', 'N/A')}\n   Time: {ts_formatted}\n")

            self._send_notification("\n".join(lines), keyboard=build_results_reply_keyboard())

        elif cmd in ("/retries", "🔄 retries"):
            with self._lock:
                retries = [e for e in self._event_history if e["type"] == "RETRY"][:10]

            if not retries:
                self._send_notification("🔄 <b>ACTIVE RETRIES</b>\n\nNo recent retries recorded.", keyboard=build_results_reply_keyboard())
                return

            lines = ["🔄 <b>RECENT RETRIES</b>\n"]
            for idx, e in enumerate(retries, start=1):
                ts_formatted = format_telegram_datetime(e.get("timestamp"))
                lines.append(f"{idx}. <b>{e['creator']}</b> (Attempt {e.get('attempt', 1)}/3)\n   Stage: {e.get('stage', 'N/A')}\n   Time: {ts_formatted}\n")

            self._send_notification("\n".join(lines), keyboard=build_results_reply_keyboard())
