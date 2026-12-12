"""
production_cmd_ui.py
====================

Phase 5.8.19 — Production CMD UI Complete Rebuild.

Real-time, responsive, single-screen terminal dashboard for AI Thumbnail Studio.
Built on an authoritative in-memory ProductionUIState object with thread-safe
event publishing and a decoupled live renderer (Rich Live + Layout/Table/Panel with
graceful ASCII fallback).

Key Architectural Principles:
1. Authoritative State: Single in-memory ProductionUIState. Workers publish events atomically;
   the renderer reads an isolated snapshot. Workers never render directly and never block.
2. Real Live Renderer: Continuous background refresh at 4 Hz via Rich Live.
3. Live Elapsed Timer: Elapsed time updates on every frame even when no events occur.
4. Concurrency-Aware: Displays 4 Gemini account slots, 1 ChatGPT fallback slot,
   Qwen status, queue counts, and peak metrics in real time.
5. Strict State Machine: Every creator transitions cleanly through authoritative states.
6. Observability-Only: UI exceptions never crash or interrupt pipeline workers.
7. Clean Terminal & Logging Decoupling: Zero DOM/Playwright/locator noise in console.
"""

from __future__ import annotations

import copy
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# Ensure Windows terminal stdout uses UTF-8 without charmap encoding errors
if sys.platform == "win32":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Rich library imports with graceful fallback detection
_RICH_AVAILABLE = False
try:
    from rich import box
    from rich.align import Align
    from rich.console import Console, Group
    from rich.layout import Layout
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    _RICH_AVAILABLE = True
except ImportError:
    _RICH_AVAILABLE = False


def _detect_unicode_supported() -> bool:
    """Check if stdout can reliably encode Unicode symbols used in dashboard."""
    if os.environ.get("TAI_ASCII_UI", "0").lower() in ("1", "true", "yes"):
        return False
    try:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        test_chars = "✓⚠✗⟳●○═─→"
        test_chars.encode(encoding)
        return True
    except Exception:
        return False


def format_pipeline_duration(seconds: float) -> str:
    """Format duration in seconds to standard string (e.g. '13m 46s', '58s', '1h 12m 30s')."""
    total_sec = max(0, int(round(seconds)))
    hours = total_sec // 3600
    mins = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hours > 0:
        return f"{hours}h {mins}m {secs}s"
    elif mins > 0:
        return f"{mins}m {secs}s"
    else:
        return f"{secs}s"


def format_failure_reason(error_msg: Optional[str], failed_stage: Optional[str] = None) -> str:
    """Format failure reason cleanly into concise, human-readable string without inventing data."""
    if not error_msg or not str(error_msg).strip():
        if failed_stage:
            return f"Pipeline failed at stage {failed_stage}"
        return "Pipeline execution failed"
    clean = str(error_msg).strip().replace("\r\n", " ").replace("\n", " ")
    clean = " ".join(clean.split())
    return clean


def render_progress_bar(current: int, total: int, width: int = 14, use_ascii: bool = False) -> str:
    """Renders a compact progress bar (e.g. '[██████████░░░░░░] 12/21')."""
    if total <= 0:
        bar = "-" * width if use_ascii else "░" * width
        return f"[{bar}] 0/0"
    clamped = max(0, min(current, total))
    filled = int(round(width * (clamped / total)))
    empty = width - filled
    char_fill = "=" if use_ascii else "█"
    char_empty = "-" if use_ascii else "░"
    bar_str = (char_fill * filled) + (char_empty * empty)
    return f"[{bar_str}] {clamped}/{total}"


def print_tai_pipeline_header() -> None:
    """Prints the authoritative clean TAI startup header."""
    b = "=" * 60
    print("\n" + b)
    print("AI THUMBNAIL STUDIO".center(60).rstrip())
    print("TAI".center(60).rstrip())
    print(b)
    print("\n  CREATOR OUTREACH PIPELINE\n")
    print("  [1] Creator Selection")
    print("  [2] Email Discovery")
    print("  [3] Thumbnail Generation")
    print("  [4] Titan Draft\n")
    print(b + "\n", flush=True)


def print_creator_selection_start() -> None:
    """Displays Module 0B creator selection stage start."""
    print("  ● CREATOR SELECTION", flush=True)
    print("    Selecting creators...\n", flush=True)


def print_creator_selection_complete(selected_count: int) -> None:
    """Displays Module 0B completion with human-readable count."""
    print("  ✓ CREATOR SELECTION COMPLETE", flush=True)
    print(f"    {selected_count} creators selected\n", flush=True)


def print_email_discovery_start(total_creators: int, active_workers: int = 12) -> None:
    """Displays automated email discovery start with active concurrent worker count."""
    actual_workers = min(total_creators, active_workers) if total_creators > 0 else active_workers
    print("  ● EMAIL DISCOVERY", flush=True)
    print("    Searching public contact information...", flush=True)
    print(f"    {actual_workers} creators processed simultaneously\n", flush=True)


def format_email_discovery_progress(
    current: int,
    total: int,
    verified: int,
    skipped_no_email: int = 0,
    manual_review: Optional[int] = None,
    active_workers: int = 12,
    use_ascii: bool = False,
    discovery_errors: int = 0,
) -> str:
    """Formats compact live progress block for concurrent email discovery."""
    bar = render_progress_bar(current, total, width=14, use_ascii=use_ascii)
    skipped = skipped_no_email if manual_review is None else manual_review
    lines = [
        f"  Email Discovery     {bar}",
        f"  ├─ Progress          : {current} / {total}",
        f"  ├─ Verified Emails   : {verified}",
        f"  ├─ Skipped — No Email: {skipped}",
    ]
    if discovery_errors > 0:
        lines.append(f"  ├─ Discovery Errors  : {discovery_errors}")
    lines.append(f"  └─ Active Workers    : {active_workers}")
    return "\n".join(lines)


def print_email_discovery_complete(
    total: int,
    verified: int,
    skipped_no_email: int = 0,
    manual_search: Optional[int] = None,
    opening_workspace: bool = False,
    elapsed_sec: Optional[float] = None,
    discovery_errors: int = 0,
) -> None:
    """Displays automated email discovery completion summary."""
    skipped = skipped_no_email if manual_search is None else manual_search
    print("  ✓ EMAIL DISCOVERY COMPLETE\n", flush=True)
    print(f"    Total Creators       : {total}", flush=True)
    print(f"    Verified Emails      : {verified}", flush=True)
    print(f"    Skipped — No Email   : {skipped}", flush=True)
    if discovery_errors > 0:
        print(f"    Discovery Errors     : {discovery_errors}", flush=True)
    if elapsed_sec is not None:
        print(f"    Elapsed              : {elapsed_sec:.2f}s", flush=True)
    print("", flush=True)


def print_manual_search_start(unresolved_count: int) -> None:
    """Displays Creator Outreach Workspace startup notice."""
    print("  ● MANUAL EMAIL SEARCH\n", flush=True)
    print(f"    Creators requiring manual review : {unresolved_count}\n", flush=True)
    print("    Creator Outreach Workspace opened.", flush=True)
    print("    Review public contact information in the workspace.\n", flush=True)


def print_manual_search_complete(verified_manually: int, no_public_email: int, remaining: int = 0) -> None:
    """Displays manual email research completion status."""
    print("  ✓ MANUAL EMAIL SEARCH COMPLETE\n", flush=True)
    print(f"    Verified Manually     : {verified_manually}", flush=True)
    print(f"    No Public Email       : {no_public_email}", flush=True)
    print(f"    Remaining             : {remaining}\n", flush=True)


def print_contact_verification_complete(ready_for_thumbnails: int, no_public_email: int, discovery_errors: int = 0) -> None:
    """Displays final contact gate verification status."""
    print("  ✓ CONTACT VERIFICATION COMPLETE\n", flush=True)
    print(f"    Ready for Thumbnail Generation : {ready_for_thumbnails}", flush=True)
    print(f"    Skipped — No Public Email      : {no_public_email}", flush=True)
    if discovery_errors > 0:
        print(f"    Discovery Errors               : {discovery_errors}", flush=True)
    print("", flush=True)


def print_thumbnail_generation_start(current_idx: int, total: int, creator_name: Optional[str] = None) -> None:
    """Displays thumbnail generation progress."""
    name_str = f" ({creator_name})" if creator_name else ""
    bar = render_progress_bar(current_idx, total, width=14)
    print("  ● THUMBNAIL GENERATION\n", flush=True)
    print(f"    Creator {current_idx} / {total}{name_str}", flush=True)
    print("    Generating thumbnail...", flush=True)
    print(f"    Progress   {bar}\n", flush=True)


def print_email_drafts_progress(current: int, total: int) -> None:
    """Displays Titan draft creation progress without claiming emails were sent."""
    bar = render_progress_bar(current, total, width=14)
    print("  ● EMAIL DRAFTS\n", flush=True)
    print("    Creating Titan Mail drafts...", flush=True)
    print(f"    Progress   {bar}", flush=True)
    print(f"    Drafts Created : {current}\n", flush=True)


def format_tai_execution_summary(
    drafting_account: str,
    total_creators: int,
    completed_count: int,
    failed_count: int,
    drafts_created_count: int,
    contact_review_required_count: int,
    public_figure_review_count: int,
    pipeline_duration_seconds: float,
    failed_creators: Optional[List[Dict[str, Any]]] = None,
    public_figure_creators: Optional[List[Dict[str, Any]]] = None,
    verified_auto_count: Optional[int] = None,
    manual_search_required_count: Optional[int] = None,
    manually_verified_count: Optional[int] = None,
    no_public_email_count: Optional[int] = None,
    thumbnail_gen_count: Optional[int] = None,
    emails_sent_count: int = 0,
    verified_emails_count: Optional[int] = None,
    skipped_no_email_count: Optional[int] = None,
    discovery_errors_count: Optional[int] = None,
    indian_drafts_count: Optional[int] = None,
    intl_drafts_count: Optional[int] = None,
    review_drafts_count: Optional[int] = None,
) -> str:
    """Formats the authoritative concise TAI Execution Summary."""
    b_double = "=" * 60
    header_width = 60
    lines = [
        b_double,
        "TAI EXECUTION SUMMARY".center(header_width).rstrip(),
        b_double,
    ]

    v_emails = verified_emails_count if verified_emails_count is not None else (
        verified_auto_count if verified_auto_count is not None else (total_creators - (manual_search_required_count or contact_review_required_count or 0))
    )
    s_emails = skipped_no_email_count if skipped_no_email_count is not None else (
        no_public_email_count if no_public_email_count is not None else (
            manual_search_required_count if manual_search_required_count is not None else contact_review_required_count
        )
    )
    t_gen = thumbnail_gen_count if thumbnail_gen_count is not None else completed_count

    has_folder_breakdown = (
        indian_drafts_count is not None
        or intl_drafts_count is not None
        or review_drafts_count is not None
    )
    ind_c = indian_drafts_count if indian_drafts_count is not None else 0
    intl_c = intl_drafts_count if intl_drafts_count is not None else 0
    rev_c = review_drafts_count if review_drafts_count is not None else 0

    sender_label = "Titan Sender          " if has_folder_breakdown else "Drafting Account      "

    if manually_verified_count is not None and manually_verified_count > 0:
        lines.extend([
            f"{sender_label} : {drafting_account}",
            f"Total Creators         : {total_creators}",
            "",
            "Email Discovery",
            f"  Verified Automatically : {v_emails}",
            f"  Manual Search Required : {manual_search_required_count or 0}",
            f"  Manually Verified      : {manually_verified_count}",
            f"  No Public Email        : {no_public_email_count or 0}",
            "",
            f"Thumbnail Generation   : {t_gen}",
        ])
        if has_folder_breakdown:
            lines.extend([
                "",
                "Titan Drafts:",
                f"  Indian Creator Outreach        : {ind_c}",
                f"  International Creator Outreach : {intl_c}",
                f"  Territory Review               : {rev_c}",
                "",
                f"Total Titan Drafts     : {drafts_created_count}",
                f"Emails Sent            : {emails_sent_count}",
            ])
        else:
            lines.extend([
                f"Email Drafts Created   : {drafts_created_count}",
                f"Emails Sent            : {emails_sent_count}",
            ])
        lines.extend([
            "",
            f"Pipeline Duration      : {format_pipeline_duration(pipeline_duration_seconds)}",
        ])
    elif (
        verified_auto_count is not None
        or verified_emails_count is not None
        or manual_search_required_count is not None
        or no_public_email_count is not None
        or skipped_no_email_count is not None
        or discovery_errors_count is not None
    ):
        lines.extend([
            f"{sender_label} : {drafting_account}",
            f"Total Creators         : {total_creators}",
            "",
            "Email Discovery",
            f"  Verified Emails      : {v_emails}",
            f"  Skipped — No Email   : {s_emails}",
        ])
        if discovery_errors_count is not None and discovery_errors_count > 0:
            lines.append(f"  Discovery Errors     : {discovery_errors_count}")
        lines.extend([
            "",
            f"Thumbnail Generation   : {t_gen}",
        ])
        if has_folder_breakdown:
            lines.extend([
                "",
                "Titan Drafts:",
                f"  Indian Creator Outreach        : {ind_c}",
                f"  International Creator Outreach : {intl_c}",
                f"  Territory Review               : {rev_c}",
                "",
                f"Total Titan Drafts     : {drafts_created_count}",
                f"Emails Sent            : {emails_sent_count}",
            ])
        else:
            lines.extend([
                f"Email Drafts Created   : {drafts_created_count}",
                f"Emails Sent            : {emails_sent_count}",
            ])
        lines.extend([
            "",
            f"Pipeline Duration      : {format_pipeline_duration(pipeline_duration_seconds)}",
        ])
    else:
        # Legacy test compatibility formatting
        lines.extend([
            f"Drafting Account    : {drafting_account}",
            f"Total Creators      : {total_creators}",
            f"Completed           : {completed_count}",
            f"Failed              : {failed_count}",
            f"Email Drafts Created: {drafts_created_count}",
            f"Contact Review Required: {contact_review_required_count}",
            f"Public Figure Review: {public_figure_review_count}",
            f"Pipeline Duration   : {pipeline_duration_seconds}s",
        ])

    if failed_creators and len(failed_creators) > 0:
        lines.append("")
        lines.append("FAILED CREATORS:")
        for r in failed_creators:
            c_name = r.get("uploader") or r.get("channel_name") or "Unknown Creator"
            err = r.get("error_reason") or "Generation/Draft failure"
            lines.append(f"- {c_name}: {err}")

    if public_figure_creators and len(public_figure_creators) > 0:
        lines.append("")
        lines.append("PUBLIC FIGURE REVIEW:")
        for r in public_figure_creators:
            c_name = r.get("uploader") or r.get("channel_name") or "Unknown Creator"
            rsn = r.get("rejection_reason") or "Gemini image generation requires recognizable public-figure depiction"
            lines.append(f"- {c_name}: {rsn}")

    # Dynamic Banner
    if failed_count == 0:
        banner = "PIPELINE COMPLETE"
    elif completed_count > 0 and failed_count > 0:
        banner = "PIPELINE COMPLETED WITH FAILURES"
    else:
        banner = "PIPELINE FAILED"

    lines.append("")
    lines.append(b_double)
    lines.append(banner.center(header_width).rstrip())
    lines.append(b_double)

    return "\n".join(lines)


def build_final_summary_text(
    drafting_account: str,
    total_creators: int,
    completed_count: int,
    failed_count: int,
    drafts_created_count: int,
    duration_seconds: float,
    failed_creators: Optional[List[Tuple[str, str]]] = None,
    status: Optional[str] = None,
    use_ascii: bool = False,
    indian_drafts_count: Optional[int] = None,
    intl_drafts_count: Optional[int] = None,
    review_drafts_count: Optional[int] = None,
) -> str:
    """
    Build the clean, minimal production final summary text with folder breakdown.
    """
    b_double = "=" * 40
    b_single = "────────────────────────────────────────" if not use_ascii else "-" * 40
    sym_fail = "✗" if not use_ascii else "[FAIL]"

    duration_str = format_pipeline_duration(duration_seconds)

    has_folder_breakdown = (
        indian_drafts_count is not None
        or intl_drafts_count is not None
        or review_drafts_count is not None
    )
    ind_c = indian_drafts_count if indian_drafts_count is not None else 0
    intl_c = intl_drafts_count if intl_drafts_count is not None else 0
    rev_c = review_drafts_count if review_drafts_count is not None else 0
    sender_label = "Titan Sender          " if has_folder_breakdown else "Drafting Account      "

    lines = [
        b_double,
        "FINAL RESULT".center(40).rstrip(),
        b_double,
        "",
        f"{sender_label} : {drafting_account}",
        "",
        f"Total Creators         : {total_creators}",
        f"Completed              : {completed_count}",
        f"Failed                 : {failed_count}",
    ]

    if has_folder_breakdown:
        lines.extend([
            "",
            "Titan Drafts:",
            f"  Indian Creator Outreach        : {ind_c}",
            f"  International Creator Outreach : {intl_c}",
            f"  Territory Review               : {rev_c}",
            "",
            f"Total Titan Drafts     : {drafts_created_count}",
            f"Emails Sent            : 0",
            "",
        ])
    else:
        lines.extend([
            f"Email Drafts Created   : {drafts_created_count}",
            "",
        ])

    if failed_creators and len(failed_creators) > 0:
        lines.append("FAILED CREATORS")
        lines.append(b_single)
        for idx, (channel_name, reason) in enumerate(failed_creators):
            clean_reason = format_failure_reason(reason)
            lines.append(f"{sym_fail} {channel_name}")
            lines.append(f"  Reason: {clean_reason}")
            if idx < len(failed_creators) - 1:
                lines.append("")
        lines.append("")

    lines.append(f"Pipeline Duration      : {duration_str}")
    lines.append("")

    if status:
        final_status = status
    elif failed_count > 0:
        final_status = "PIPELINE COMPLETED WITH FAILURES"
    else:
        final_status = "PIPELINE COMPLETE"

    lines.append(b_double)
    lines.append(final_status.center(40).rstrip())
    lines.append(b_double)

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Authoritative State Data Structures
# ---------------------------------------------------------------------------

CREATOR_STATES = [
    "QUEUED",
    "FETCHING",
    "PREPARING",
    "GEMINI_QUEUED",
    "GEMINI_ACCOUNT_1",
    "GEMINI_ACCOUNT_2",
    "GEMINI_ACCOUNT_3",
    "GEMINI_ACCOUNT_4",
    "GEMINI_OUTPUT",
    "GEMINI_REFUSED",
    "CHATGPT_FALLBACK_QUEUED",
    "CHATGPT_FALLBACK",
    "IMAGE_GUARD",
    "QA",
    "N8",
    "N9",
    "TITAN_DRAFT",
    "COMPLETE",
    "COMPLETED",
    "FAILED",
]


@dataclass
class CreatorUIState:
    """Status entry for a single creator lead."""
    index: int
    video_id: str
    channel_name: Optional[str] = None
    state: str = "QUEUED"  # Must be one of CREATOR_STATES
    provider: str = "Gemini"
    account_id: str = "-"
    start_time: float = field(default_factory=time.perf_counter)
    end_time: Optional[float] = None
    elapsed_seconds: float = 0.0
    fallback_occurred: bool = False
    error_message: Optional[str] = None
    draft_id: Optional[str] = None

    @property
    def display_elapsed(self) -> str:
        t = self.elapsed_seconds if self.end_time else (time.perf_counter() - self.start_time)
        return f"{int(t)}s"


# Legacy alias for backward compatibility
CreatorProgressItem = CreatorUIState


@dataclass
class AccountUIState:
    """Live state of one of the 4 Gemini browser accounts."""
    account_id: str
    slot: int
    status: str = "IDLE"  # IDLE, ACTIVE, ERROR, PAUSED
    current_video_id: str = "-"
    current_creator_index: Optional[int] = None
    job_start_time: Optional[float] = None


# Legacy alias for backward compatibility
GeminiAccountSlot = AccountUIState


@dataclass
class ChatGPTUIState:
    """Live state of the decoupled ChatGPT fallback worker."""
    status: str = "IDLE"  # IDLE, ACTIVE, COMPLETED, FAILED
    active: bool = False
    creator_id: str = "-"
    current_creator_index: Optional[int] = None
    started_at: Optional[float] = None
    completed_count: int = 0
    failed_count: int = 0
    peak: int = 0


@dataclass
class EventUIState:
    """A timestamped recent milestone event."""
    timestamp: str
    icon: str
    message: str

    def format_text(self) -> str:
        return f"[{self.timestamp}] {self.icon} {self.message}"


@dataclass
class ProductionUIStateSnapshot:
    """Immutable point-in-time snapshot of the UI state passed to the renderer."""
    run_started_at: float
    run_ended_at: Optional[float]
    is_running: bool
    total_creators: int
    creators: Dict[str, CreatorUIState]
    creator_order: List[str]
    gemini_accounts: Dict[str, AccountUIState]
    chatgpt: ChatGPTUIState
    completed_count: int
    failed_count: int
    gemini_success_count: int
    gemini_refusal_count: int
    chatgpt_success_count: int
    qa_success_count: int
    n8_success_count: int
    n9_drafts_count: int
    peak_gemini_active: int
    peak_chatgpt_active: int
    recent_events: List[EventUIState]
    mode: str
    max_gemini_workers: int
    max_chatgpt_workers: int
    drafting_account: Optional[str] = None


class ProductionUIState:
    """
    Authoritative in-memory state model for production runs.
    Thread-safe and strictly encapsulated. Workers mutate state via methods.
    The renderer retrieves snapshots.
    """

    def __init__(
        self,
        total_creators: int = 0,
        max_gemini_workers: int = 4,
        max_chatgpt_workers: int = 1,
        mode: str = "DRAFT ONLY",
        drafting_account: Optional[str] = None,
    ) -> None:
        self._lock = threading.Lock()
        self.run_started_at = time.perf_counter()
        self.run_ended_at: Optional[float] = None
        self.is_running = False
        self.total_creators = total_creators
        self.max_gemini_workers = max_gemini_workers
        self.max_chatgpt_workers = max_chatgpt_workers
        self.mode = mode
        self.drafting_account = drafting_account

        # Accounts
        self.gemini_accounts: Dict[str, AccountUIState] = {
            f"ACCOUNT_{i}": AccountUIState(account_id=f"ACCOUNT_{i}", slot=i)
            for i in range(1, max_gemini_workers + 1)
        }

        # ChatGPT Fallback
        self.chatgpt = ChatGPTUIState()

        # Creators
        self.creators: Dict[str, CreatorUIState] = {}
        self.creator_order: List[str] = []

        # Metrics & Counters
        self.completed_count = 0
        self.failed_count = 0
        self.gemini_success_count = 0
        self.gemini_refusal_count = 0
        self.chatgpt_success_count = 0
        self.qa_success_count = 0
        self.n8_success_count = 0
        self.n9_drafts_count = 0
        self.peak_gemini_active = 0
        self.peak_chatgpt_active = 0

        # Recent events
        self.recent_events: List[EventUIState] = []
        self._max_recent_events = 8

    def register_creator(self, video_id: str, index: int) -> None:
        with self._lock:
            if video_id not in self.creators:
                self.creators[video_id] = CreatorUIState(index=index, video_id=video_id)
                self.creator_order.append(video_id)
            if index > self.total_creators:
                self.total_creators = index

    def set_creator_stage(self, video_id: str, stage: str, provider: Optional[str] = None) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.state = stage
            if provider:
                item.provider = provider

    def acquire_gemini_account(self, video_id: str, account_id: str) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            acc_num = account_id.replace("ACCOUNT_", "")
            item.state = f"GEMINI_ACCOUNT_{acc_num}" if acc_num in ("1", "2", "3", "4") else "GEMINI"
            item.account_id = account_id
            item.provider = f"Gemini / {account_id}"

            if account_id in self.gemini_accounts:
                acc = self.gemini_accounts[account_id]
                acc.status = "ACTIVE"
                acc.current_video_id = video_id
                acc.current_creator_index = item.index
                acc.job_start_time = time.perf_counter()

            active_cnt = sum(1 for a in self.gemini_accounts.values() if a.status == "ACTIVE")
            if active_cnt > self.peak_gemini_active:
                self.peak_gemini_active = active_cnt

            self._add_event_unlocked("→", f"{video_id} acquired {account_id}")

    def release_gemini_account(self, video_id: str, account_id: str) -> None:
        with self._lock:
            if account_id in self.gemini_accounts:
                acc = self.gemini_accounts[account_id]
                acc.status = "IDLE"
                acc.current_video_id = "-"
                acc.current_creator_index = None
                acc.job_start_time = None

    def record_gemini_success(self, video_id: str, account_id: str, elapsed_s: float) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.state = "QA"
            item.account_id = account_id
            self.gemini_success_count += 1
            self._add_event_unlocked("✓", f"{video_id} → Gemini success ({account_id}) in {int(elapsed_s)}s")

    def record_gemini_refusal(self, video_id: str, account_id: str, reason: str) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.state = "GEMINI_REFUSED"
            item.fallback_occurred = True
            self.gemini_refusal_count += 1
            self._add_event_unlocked("⚠", f"{video_id} → Gemini refusal → ChatGPT fallback started")

    def record_chatgpt_start(self, video_id: str) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.state = "CHATGPT_FALLBACK"
            item.fallback_occurred = True
            item.provider = "ChatGPT Fallback"
            self.chatgpt.status = "ACTIVE"
            self.chatgpt.active = True
            self.chatgpt.creator_id = video_id
            self.chatgpt.current_creator_index = item.index
            self.chatgpt.started_at = time.perf_counter()
            self.chatgpt.peak = max(self.chatgpt.peak, 1)
            self.peak_chatgpt_active = max(self.peak_chatgpt_active, 1)
            self._add_event_unlocked("⟳", f"{video_id} → ChatGPT fallback generating...")

    def record_chatgpt_success(self, video_id: str, elapsed_s: float) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.state = "QA"
            self.chatgpt_success_count += 1
            self.chatgpt.completed_count += 1
            self.chatgpt.status = "IDLE"
            self.chatgpt.active = False
            self.chatgpt.creator_id = "-"
            self.chatgpt.current_creator_index = None
            self.chatgpt.started_at = None
            self._add_event_unlocked("✓", f"{video_id} → ChatGPT fallback success in {int(elapsed_s)}s")

    def record_chatgpt_failed(self, video_id: str, reason: str) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.state = "FAILED"
            item.error_message = f"ChatGPT fallback failed: {reason}"
            self.chatgpt.failed_count += 1
            self.chatgpt.status = "IDLE"
            self.chatgpt.active = False
            self.chatgpt.creator_id = "-"
            self.chatgpt.current_creator_index = None
            self.chatgpt.started_at = None
            self._add_event_unlocked("✗", f"{video_id} → ChatGPT fallback failed: {reason[:35]}")

    def record_same_as_original_rejected(self, video_id: str, provider: str, reason: str) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            self._add_event_unlocked("⚠", f"{video_id} → SAME_AS_ORIGINAL rejected → Gemini retry")

    def record_qa_result(self, video_id: str, passed: bool, score: float = 100.0) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            if passed:
                item.state = "N8"
                self.qa_success_count += 1
                self._add_event_unlocked("✓", f"{video_id} → QA passed (score={int(score)})")
            else:
                item.state = "FAILED"
                self._add_event_unlocked("✗", f"{video_id} → QA failed")

    def record_n8_personalization(self, video_id: str, success: bool) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            if success:
                item.state = "N9"
                self.n8_success_count += 1
                self._add_event_unlocked("✓", f"{video_id} → N.8 personalization complete")
            else:
                item.state = "FAILED"
                self._add_event_unlocked("✗", f"{video_id} → N.8 personalization failed")

    def record_n9_draft_result(self, video_id: str, success: bool, draft_id: Optional[str] = None) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            if success:
                item.draft_id = draft_id
                self.n9_drafts_count += 1
                self._add_event_unlocked("✓", f"{video_id} → Titan draft created ({draft_id or 'OK'})")
            else:
                self._add_event_unlocked("✗", f"{video_id} → Titan draft creation failed")

    def set_creator_channel_name(self, video_id: str, channel_name: str) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.channel_name = channel_name

    def complete_creator(
        self,
        video_id: str,
        success: bool,
        error_msg: Optional[str] = None,
        channel_name: Optional[str] = None,
    ) -> None:
        with self._lock:
            item = self._get_or_create_item_unlocked(video_id)
            item.end_time = time.perf_counter()
            item.elapsed_seconds = item.end_time - item.start_time
            if channel_name:
                item.channel_name = channel_name
            if success:
                if item.state != "COMPLETE":
                    item.state = "COMPLETE"
                    self.completed_count += 1
                    self._add_event_unlocked("✓", f"{video_id} → COMPLETE in {item.display_elapsed}")
            else:
                is_pub_fig = "PUBLIC_FIGURE" in (error_msg or "")
                if is_pub_fig:
                    item.state = "PUBLIC_FIGURE_REVIEW"
                    item.error_message = error_msg
                    err_clean = (error_msg or "Public figure review").replace("\n", " ")[:40]
                    self._add_event_unlocked("⚠", f"{video_id} → public figure review: {err_clean}")
                elif item.state != "FAILED":
                    item.state = "FAILED"
                    item.error_message = error_msg
                    self.failed_count += 1
                    err_clean = (error_msg or "Pipeline failure").replace("\n", " ")[:40]
                    self._add_event_unlocked("✗", f"{video_id} → failed: {err_clean}")
                else:
                    if error_msg:
                        item.error_message = error_msg

    def add_custom_event(self, icon: str, message: str) -> None:
        with self._lock:
            self._add_event_unlocked(icon, message)

    def snapshot(self) -> ProductionUIStateSnapshot:
        with self._lock:
            return ProductionUIStateSnapshot(
                run_started_at=self.run_started_at,
                run_ended_at=self.run_ended_at,
                is_running=self.is_running,
                total_creators=self.total_creators,
                creators=copy.deepcopy(self.creators),
                creator_order=list(self.creator_order),
                gemini_accounts=copy.deepcopy(self.gemini_accounts),
                chatgpt=copy.deepcopy(self.chatgpt),
                completed_count=self.completed_count,
                failed_count=self.failed_count,
                gemini_success_count=self.gemini_success_count,
                gemini_refusal_count=self.gemini_refusal_count,
                chatgpt_success_count=self.chatgpt_success_count,
                qa_success_count=self.qa_success_count,
                n8_success_count=self.n8_success_count,
                n9_drafts_count=self.n9_drafts_count,
                peak_gemini_active=self.peak_gemini_active,
                peak_chatgpt_active=self.peak_chatgpt_active,
                recent_events=list(self.recent_events),
                mode=self.mode,
                max_gemini_workers=self.max_gemini_workers,
                max_chatgpt_workers=self.max_chatgpt_workers,
                drafting_account=self.drafting_account,
            )

    def _get_or_create_item_unlocked(self, video_id: str) -> CreatorUIState:
        if video_id not in self.creators:
            idx = len(self.creator_order) + 1
            self.creators[video_id] = CreatorUIState(index=idx, video_id=video_id)
            self.creator_order.append(video_id)
            if idx > self.total_creators:
                self.total_creators = idx
        return self.creators[video_id]

    def _add_event_unlocked(self, icon: str, message: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        self.recent_events.append(EventUIState(timestamp=ts, icon=icon, message=message))
        if len(self.recent_events) > self._max_recent_events:
            self.recent_events.pop(0)


# ---------------------------------------------------------------------------
# Production CMD UI Manager & Live Renderer
# ---------------------------------------------------------------------------

class ProductionCmdUI:
    """
    Centralized terminal dashboard manager for live production runs.
    Uses Rich Live + Table/Panel for interactive terminal sessions,
    with an automatic non-flickering ASCII fallback.
    """

    def __init__(
        self,
        total_creators: int = 0,
        max_gemini_workers: int = 4,
        max_chatgpt_workers: int = 1,
        mode: str = "DRAFT ONLY",
        use_ascii_symbols: Optional[bool] = None,
        refresh_interval_s: float = 0.25,
    ) -> None:
        self.state = ProductionUIState(
            total_creators=total_creators,
            max_gemini_workers=max_gemini_workers,
            max_chatgpt_workers=max_chatgpt_workers,
            mode=mode,
        )
        self.refresh_interval_s = refresh_interval_s

        if use_ascii_symbols is not None:
            self.use_ascii_symbols = use_ascii_symbols
        else:
            self.use_ascii_symbols = not _detect_unicode_supported()

        self._render_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._console = Console(force_terminal=True, highlight=False) if _RICH_AVAILABLE else None
        self._live: Optional[Live] = None

        self._setup_symbols()

    def _setup_symbols(self) -> None:
        if self.use_ascii_symbols:
            self.sym_ok = "[OK]"
            self.sym_warn = "[WARN]"
            self.sym_fail = "[FAIL]"
            self.sym_run = "[RUN]"
            self.sym_active = "[*]"
            self.sym_idle = "[o]"
            self.sym_arrow = "->"
            self.border_double = "="
            self.border_single = "-"
        else:
            self.sym_ok = "✓"
            self.sym_warn = "⚠"
            self.sym_fail = "✗"
            self.sym_run = "⟳"
            self.sym_active = "●"
            self.sym_idle = "○"
            self.sym_arrow = "→"
            self.border_double = "═"
            self.border_single = "─"

    # Backward-compatible property delegates
    @property
    def total_creators(self) -> int:
        return self.state.total_creators

    @total_creators.setter
    def total_creators(self, val: int) -> None:
        with self.state._lock:
            self.state.total_creators = val

    @property
    def max_gemini_workers(self) -> int:
        return self.state.max_gemini_workers

    @property
    def max_chatgpt_workers(self) -> int:
        return self.state.max_chatgpt_workers

    @property
    def mode(self) -> str:
        return self.state.mode

    @property
    def start_time(self) -> float:
        return self.state.run_started_at

    @property
    def end_time(self) -> Optional[float]:
        return self.state.run_ended_at

    @property
    def is_running(self) -> bool:
        return self.state.is_running

    @property
    def gemini_accounts(self) -> Dict[str, AccountUIState]:
        return self.state.gemini_accounts

    @property
    def creators(self) -> Dict[str, CreatorUIState]:
        return self.state.creators

    @property
    def creator_order(self) -> List[str]:
        return self.state.creator_order

    @property
    def completed_count(self) -> int:
        return self.state.completed_count

    @property
    def failed_count(self) -> int:
        return self.state.failed_count

    @property
    def gemini_success_count(self) -> int:
        return self.state.gemini_success_count

    @property
    def gemini_refusal_count(self) -> int:
        return self.state.gemini_refusal_count

    @property
    def chatgpt_success_count(self) -> int:
        return self.state.chatgpt_success_count

    @property
    def qa_success_count(self) -> int:
        return self.state.qa_success_count

    @property
    def n8_success_count(self) -> int:
        return self.state.n8_success_count

    @property
    def n9_drafts_count(self) -> int:
        return self.state.n9_drafts_count

    @property
    def peak_gemini_active(self) -> int:
        return self.state.peak_gemini_active

    @property
    def peak_chatgpt_active(self) -> int:
        return self.state.peak_chatgpt_active

    @property
    def chatgpt_status(self) -> str:
        return self.state.chatgpt.status

    @property
    def chatgpt_current_video_id(self) -> str:
        return self.state.chatgpt.creator_id

    @property
    def chatgpt_active_count(self) -> int:
        return 1 if self.state.chatgpt.active else 0

    @property
    def chatgpt_completed_count(self) -> int:
        return self.state.chatgpt.completed_count

    @property
    def recent_events(self) -> List[str]:
        return [e.format_text() for e in self.state.recent_events]

    # ---------------------------------------------------------------------------
    # Lifecycle Controls
    # ---------------------------------------------------------------------------
    def start(self, total_creators: Optional[int] = None) -> None:
        """Start the live dashboard and launch the background renderer."""
        with self.state._lock:
            if total_creators is not None:
                self.state.total_creators = total_creators
            self.state.run_started_at = time.perf_counter()
            self.state.is_running = True
            self._stop_event.clear()

        # Enforce clean console vs full file logging separation
        try:
            from modules.logging_config import configure_console_logging
            configure_console_logging(enable_clean_ui=True)
        except Exception:
            pass

        # If Rich is available and stdout is a TTY (or not disabled), start Rich Live
        no_live = os.environ.get("TAI_NO_LIVE_UI", "0").lower() in ("1", "true", "yes")
        is_interactive = sys.stdout.isatty() or os.environ.get("TAI_FORCE_LIVE_UI", "0") == "1"

        if _RICH_AVAILABLE and not no_live and is_interactive:
            try:
                initial_renderable = self._build_rich_dashboard(self.state.snapshot())
                self._live = Live(
                    initial_renderable,
                    console=self._console,
                    refresh_per_second=4,
                    transient=False,
                    auto_refresh=False,
                )
                self._live.start()
            except Exception:
                self._live = None

        # Start non-blocking periodic render thread
        self._render_thread = threading.Thread(
            target=self._render_loop,
            name="ProductionCmdUIRenderer",
            daemon=True,
        )
        self._render_thread.start()

    def stop(self) -> None:
        """Stop background rendering and display the final summary card."""
        with self.state._lock:
            if not self.state.is_running:
                return
            self.state.is_running = False
            self.state.run_ended_at = time.perf_counter()
            self._stop_event.set()

        if self._render_thread and self._render_thread.is_alive():
            self._render_thread.join(timeout=1.5)

        if self._live is not None:
            try:
                self._live.stop()
            except Exception:
                pass
            self._live = None

        # Print authoritative final completion card
        self.render_final_summary()

    # ---------------------------------------------------------------------------
    # Milestone Event Updates (Delegated atomically to ProductionUIState)
    # ---------------------------------------------------------------------------
    def register_creator(self, video_id: str, index: int) -> None:
        self.state.register_creator(video_id, index)

    def on_creator_started(self, video_id: str, stage: str = "PREPARING") -> None:
        self.state.set_creator_stage(video_id, stage)
        self.state.add_custom_event("⟳", f"{video_id} started {stage}")

    def on_stage_event(self, video_id: str, stage: str) -> None:
        self.state.set_creator_stage(video_id, stage)

    def on_gemini_account_acquired(self, video_id: str, account_id: str) -> None:
        self.state.acquire_gemini_account(video_id, account_id)

    def on_gemini_account_released(self, video_id: str, account_id: str) -> None:
        self.state.release_gemini_account(video_id, account_id)

    def on_gemini_success(self, video_id: str, account_id: str, elapsed_s: float) -> None:
        self.state.record_gemini_success(video_id, account_id, elapsed_s)

    def on_gemini_refusal(self, video_id: str, account_id: str, reason: str) -> None:
        self.state.record_gemini_refusal(video_id, account_id, reason)

    def on_chatgpt_fallback_queued(self, video_id: str) -> None:
        self.state.set_creator_stage(video_id, "CHATGPT_FALLBACK_QUEUED")
        self.state.add_custom_event("⟳", f"{video_id} queued for ChatGPT fallback")

    def on_chatgpt_fallback_start(self, video_id: str) -> None:
        self.state.record_chatgpt_start(video_id)

    def on_chatgpt_fallback_success(self, video_id: str, elapsed_s: float) -> None:
        self.state.record_chatgpt_success(video_id, elapsed_s)

    def on_chatgpt_fallback_failed(self, video_id: str, reason: str) -> None:
        self.state.record_chatgpt_failed(video_id, reason)

    def on_same_as_original_rejected(self, video_id: str, provider: str, reason: str) -> None:
        self.state.record_same_as_original_rejected(video_id, provider, reason)

    def on_qa_result(self, video_id: str, passed: bool, score: float = 100.0) -> None:
        self.state.record_qa_result(video_id, passed, score)

    def on_n8_personalization(self, video_id: str, success: bool) -> None:
        self.state.record_n8_personalization(video_id, success)

    def on_n9_draft_result(self, video_id: str, success: bool, draft_id: Optional[str] = None) -> None:
        self.state.record_n9_draft_result(video_id, success, draft_id)

    def set_creator_channel_name(self, video_id: str, channel_name: str) -> None:
        self.state.set_creator_channel_name(video_id, channel_name)

    def on_creator_completed(
        self,
        video_id: str,
        success: bool,
        error_msg: Optional[str] = None,
        channel_name: Optional[str] = None,
    ) -> None:
        self.state.complete_creator(video_id, success, error_msg, channel_name=channel_name)

    # ---------------------------------------------------------------------------
    # Render Loop
    # ---------------------------------------------------------------------------
    def _render_loop(self) -> None:
        """Background loop continuously updating the live dashboard at 4 Hz."""
        while not self._stop_event.is_set():
            try:
                snap = self.state.snapshot()
                if self._live is not None:
                    renderable = self._build_rich_dashboard(snap)
                    self._live.update(renderable, refresh=True)
            except Exception:
                pass

            time.sleep(self.refresh_interval_s)

    # ---------------------------------------------------------------------------
    # Rich Dashboard Builder
    # ---------------------------------------------------------------------------
    def _build_rich_dashboard(self, snap: ProductionUIStateSnapshot) -> Any:
        """Build a consolidated Rich renderable layout matching production specs."""
        now = time.perf_counter()
        elapsed_total = (snap.run_ended_at or now) - snap.run_started_at
        mins, secs = divmod(int(elapsed_total), 60)
        runtime_str = f"{mins:02d}:{secs:02d}"

        # 1. Header & Run Status
        header_text = Text.assemble(
            ("AI THUMBNAIL STUDIO  ", "bold cyan"),
            ("LIVE PRODUCTION RUN\n", "bold white"),
            (f"● RUNNING    Creators {snap.total_creators}    Completed {snap.completed_count}    Failed {snap.failed_count}    Elapsed {runtime_str}", "bold yellow"),
        )
        header_panel = Panel(Align.center(header_text), box=box.ROUNDED, style="cyan")

        # 2. Creator Pipeline Table (Left)
        creator_table = Table(
            title="CREATOR PIPELINE",
            box=box.ROUNDED,
            show_header=True,
            header_style="bold cyan",
            expand=True,
        )
        creator_table.add_column("#", justify="right", width=3)
        creator_table.add_column("Video ID", width=14)
        creator_table.add_column("State", width=18)
        creator_table.add_column("Elapsed", justify="right", width=6)

        if not snap.creator_order:
            creator_table.add_row("-", "No creators", "[dim]QUEUED[/dim]", "-")
        else:
            for vid in snap.creator_order:
                item = snap.creators.get(vid)
                if not item:
                    continue
                state_str = self._format_state_styled(item)
                el_str = item.display_elapsed if item.state in ("COMPLETE", "FAILED") else f"{int(now - item.start_time)}s"
                creator_table.add_row(f"{item.index:02d}", item.video_id, state_str, el_str)

        # 3. Gemini Pool Table (Right Top)
        gemini_table = Table(
            title="GEMINI POOL (4 Concurrent)",
            box=box.ROUNDED,
            show_header=True,
            header_style="bold green",
            expand=True,
        )
        gemini_table.add_column("Slot", width=10)
        gemini_table.add_column("Status", width=10)
        gemini_table.add_column("Active Creator", width=14)

        active_gemini_cnt = 0
        for acc_id in sorted(snap.gemini_accounts.keys()):
            acc = snap.gemini_accounts[acc_id]
            if acc.status == "ACTIVE":
                active_gemini_cnt += 1
                status_txt = Text("● ACTIVE", style="bold green")
                curr_c = acc.current_video_id
            else:
                status_txt = Text("○ IDLE", style="dim white")
                curr_c = "—"
            gemini_table.add_row(acc.account_id, status_txt, curr_c)

        queued_creators = sum(1 for c in snap.creators.values() if c.state in ("QUEUED", "PREPARING", "GEMINI_QUEUED"))
        gemini_footer = Text.assemble(
            (f"Active: {active_gemini_cnt} / {snap.max_gemini_workers}    ", "bold green"),
            (f"Queue: {queued_creators}    ", "bold white"),
            (f"Peak: {snap.peak_gemini_active} / {snap.max_gemini_workers}", "bold yellow"),
        )
        gemini_panel = Panel(Group(gemini_table, Align.center(gemini_footer)), box=box.ROUNDED, style="green")

        # 4. ChatGPT Fallback Panel (Left Bottom)
        chatgpt_stat = snap.chatgpt
        if chatgpt_stat.active:
            cg_status_txt = Text("● GENERATING", style="bold magenta")
            cg_creator = chatgpt_stat.creator_id
            cg_active_str = "1 / 1"
            cg_el = f"{int(now - (chatgpt_stat.started_at or now))}s"
        else:
            cg_status_txt = Text("○ IDLE", style="dim white")
            cg_creator = "—"
            cg_active_str = "0 / 1"
            cg_el = "—"

        cg_text = Text.assemble(
            ("Status:     ", "bold"), cg_status_txt, ("\n", ""),
            (f"Creator:    {cg_creator}\n", "white"),
            (f"Active:     {cg_active_str}    Completed: {chatgpt_stat.completed_count}    Peak: {snap.peak_chatgpt_active} / 1\n", "white"),
            (f"Elapsed:    {cg_el}", "dim white"),
        )
        chatgpt_panel = Panel(cg_text, title="CHATGPT FALLBACK (Max 1)", box=box.ROUNDED, style="magenta")

        # 5. Pipeline Summary Panel (Right Bottom)
        try:
            from modules.ois_client import is_ois_required
            ois_mode_label = (
                "SHADOW"
                if os.getenv("TAI_OIS_SHADOW_MODE") in ("1", "true", "True")
                else ("FAIL-CLOSED ACTIVE" if is_ois_required() else "OPTIONAL (STANDALONE)")
            )
            ois_mode_style = "bold white on dark_blue" if is_ois_required() else "bold green"
        except Exception:
            ois_mode_label = "OPTIONAL (STANDALONE)"
            ois_mode_style = "bold green"
        summary_text = Text.assemble(
            (f"Gemini:     {snap.gemini_success_count:<4}    ChatGPT: {snap.chatgpt_success_count}\n", "white"),
            (f"Completed:  {snap.completed_count} / {snap.total_creators}    Failed:  {snap.failed_count}\n", "white"),
            (f"QA Passed:  {snap.qa_success_count:<4}    N.8:     {snap.n8_success_count}\n", "white"),
            (f"Titan Drafts: {snap.n9_drafts_count}    ", "bold green"),
            ("OIS Integration: ", "bold cyan"),
            (ois_mode_label, ois_mode_style),
        )
        summary_panel = Panel(summary_text, title="PIPELINE SUMMARY", box=box.ROUNDED, style="yellow")

        # 6. Recent Events Panel
        events_lines = []
        if not snap.recent_events:
            events_lines.append(Text("  (Waiting for pipeline events...)", style="dim white"))
        else:
            for ev in snap.recent_events[-6:]:
                icon_style = "green" if ev.icon == "✓" else ("yellow" if ev.icon in ("⚠", "→") else ("red" if ev.icon == "✗" else "cyan"))
                events_lines.append(Text.assemble(
                    (f"[{ev.timestamp}] ", "dim white"),
                    (f"{ev.icon} ", f"bold {icon_style}"),
                    (ev.message, "white"),
                ))
        events_panel = Panel(Group(*events_lines), title="RECENT EVENTS", box=box.ROUNDED, style="blue")

        # 7. Footer Bar
        footer_text = Text.assemble(
            ("RUNNING  ●  ", "bold green"),
            (f"{snap.max_gemini_workers} Gemini / {snap.max_chatgpt_workers} ChatGPT fallback", "bold white"),
        )
        footer_panel = Panel(Align.center(footer_text), box=box.ROUNDED, style="green")

        # Consolidated Layout Table
        main_grid = Table.grid(expand=True)
        main_grid.add_column(ratio=1)
        main_grid.add_column(ratio=1)
        main_grid.add_row(creator_table, gemini_panel)
        main_grid.add_row(chatgpt_panel, summary_panel)

        return Group(
            header_panel,
            main_grid,
            events_panel,
            footer_panel,
        )

    def _format_state_styled(self, item: CreatorUIState) -> Any:
        """Format creator state with Rich colored styling."""
        st = item.state
        if st in ("COMPLETE", "COMPLETED"):
            return Text(f"✓ COMPLETED", style="bold green")
        elif st == "FAILED":
            return Text(f"✗ FAILED", style="bold red")
        elif st.startswith("GEMINI_ACCOUNT_") or st.startswith("GEMINI_A") or st.startswith("GEMINI A"):
            acc_num = st.replace("GEMINI_ACCOUNT_", "A").replace("GEMINI_A", "A").replace("GEMINI A", "A")
            return Text(f"GEMINI {acc_num}", style="bold green")
        elif st == "GEMINI":
            return Text("GEMINI", style="bold green")
        elif st == "GEMINI_REFUSED":
            return Text("GEMINI REFUSED", style="bold yellow")
        elif st in ("CHATGPT_FALLBACK", "CHATGPT FALLBACK"):
            return Text("CHATGPT FALLBACK", style="bold magenta")
        elif st in ("CHATGPT_FALLBACK_QUEUED", "CHATGPT QUEUED"):
            return Text("CHATGPT QUEUED", style="yellow")
        elif st in ("GEMINI_OUTPUT", "GEMINI OUTPUT", "IMAGE_GUARD"):
            return Text("GEMINI OUTPUT", style="cyan")
        elif st in ("QA", "QA_CHECK", "QA CHECK"):
            return Text("QA", style="cyan")
        elif st in ("N8", "N.8", "N.8 OUTREACH", "PERSONALIZATION"):
            return Text("N.8", style="cyan")
        elif st in ("N9", "N.9", "TITAN_DRAFT", "TITAN DRAFT"):
            return Text("TITAN DRAFT", style="cyan")
        elif st == "PREPARING":
            return Text("PREPARING", style="cyan")
        elif st == "FETCHING":
            return Text("FETCHING", style="cyan")
        elif st in ("GEMINI_QUEUED", "GEMINI QUEUED"):
            return Text("GEMINI QUEUED", style="blue")
        else:
            return Text("QUEUED", style="dim white")

    # ---------------------------------------------------------------------------
    # String Snapshot Renderers (Fallback & Testing Compatibility)
    # ---------------------------------------------------------------------------
    def render_header_to_string(self) -> str:
        """Render the top banner and run configuration as a plain string."""
        snap = self.state.snapshot()
        b_double = self.border_double * 60
        lines = [
            b_double,
            "                 AI THUMBNAIL STUDIO",
            "                  PRODUCTION RUN",
            b_double,
            "",
            "RUN",
            f"  Creators        {snap.total_creators}",
            f"  Gemini          {snap.max_gemini_workers} concurrent",
            f"  ChatGPT         {snap.max_chatgpt_workers} fallback",
            f"  Mode            {snap.mode}",
        ]
        return "\n".join(lines)

    def render_progress_to_string(self) -> str:
        """Render creator progress list as a plain string."""
        snap = self.state.snapshot()
        b_single = self.border_single * 60
        lines = [
            b_single,
            "PROGRESS",
            b_single,
            "",
        ]

        if not snap.creator_order:
            lines.append("  (No creators loaded)")
        else:
            for vid in snap.creator_order:
                item = snap.creators[vid]
                if item.state == "COMPLETE":
                    if item.fallback_occurred:
                        lines.append(f"  {self.sym_warn} {item.index:02d}  {item.video_id:<22} Gemini REFUSED")
                        lines.append(f"                               {self.sym_arrow} ChatGPT FALLBACK      {item.display_elapsed}")
                    else:
                        prov = item.provider if "Gemini" in item.provider else f"Gemini / {item.account_id}"
                        lines.append(f"  {self.sym_ok} {item.index:02d}  {item.video_id:<22} {prov:<22} {item.display_elapsed}")
                elif item.state in ("PUBLIC_FIGURE_REVIEW", "PUBLIC_FIGURE_UNSUPPORTED"):
                    lines.append(f"  {self.sym_warn} {item.index:02d}  {item.video_id:<22} PUBLIC FIGURE REVIEW")
                elif item.state == "FAILED":
                    err_hint = f"FAILED: {item.error_message[:20]}" if item.error_message else "FAILED"
                    lines.append(f"  {self.sym_fail} {item.index:02d}  {item.video_id:<22} {item.provider:<22} {err_hint}")
                elif item.state == "GEMINI_REFUSED":
                    lines.append(f"  {self.sym_warn} {item.index:02d}  {item.video_id:<22} Gemini REFUSED")
                    lines.append(f"                               {self.sym_arrow} ChatGPT FALLBACK      generating...")
                elif item.state == "CHATGPT_FALLBACK":
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} ChatGPT FALLBACK       generating...")
                elif item.state.startswith("GEMINI"):
                    prov = f"Gemini / {item.account_id}" if item.account_id != "-" else "Gemini"
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} {prov:<22} generating...")
                elif item.state == "PREPARING":
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} Preparation            preparing...")
                elif item.state == "IMAGE_GUARD":
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} Image Guard             verifying...")
                elif item.state == "QA":
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} QA Checker             evaluating...")
                elif item.state in ("N8", "N.8"):
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} Personalization        drafting...")
                elif item.state in ("N9", "N.9"):
                    lines.append(f"  {self.sym_run} {item.index:02d}  {item.video_id:<22} Titan Email Draft      creating...")
                else:
                    lines.append(f"    {item.index:02d}  {item.video_id:<22} —                      QUEUED")

        lines.append("")
        lines.append(f"  Completed: {snap.completed_count} / {snap.total_creators}")
        return "\n".join(lines)

    def render_gemini_pool_to_string(self) -> str:
        """Render Gemini worker accounts pool state as a plain string."""
        snap = self.state.snapshot()
        b_single = self.border_single * 60
        lines = [
            b_single,
            "GEMINI POOL",
            b_single,
            "",
        ]

        active_cnt = 0
        for acc_id in sorted(snap.gemini_accounts.keys()):
            acc = snap.gemini_accounts[acc_id]
            if acc.status == "ACTIVE":
                active_cnt += 1
                sym = self.sym_active
                status_lbl = "ACTIVE"
                c_idx_str = f"Creator {acc.current_creator_index:02d}" if acc.current_creator_index else f"Creator {acc.current_video_id}"
                lines.append(f"  {acc.account_id:<11} {sym} {status_lbl:<10} {c_idx_str}")
            else:
                sym = self.sym_idle
                status_lbl = "IDLE"
                lines.append(f"  {acc.account_id:<11} {sym} {status_lbl:<10} —")

        lines.append("")
        lines.append(f"  Active: {active_cnt} / {snap.max_gemini_workers}")
        lines.append(f"  Peak:   {snap.peak_gemini_active} / {snap.max_gemini_workers}")
        return "\n".join(lines)

    def render_chatgpt_fallback_to_string(self) -> str:
        """Render decoupled ChatGPT fallback state as a plain string."""
        snap = self.state.snapshot()
        b_single = self.border_single * 60
        lines = [
            b_single,
            "CHATGPT FALLBACK",
            b_single,
            "",
        ]

        cg = snap.chatgpt
        if cg.active:
            sym = self.sym_active
            status_lbl = "ACTIVE"
            c_idx_str = f"Creator {cg.current_creator_index:02d}" if cg.current_creator_index else f"Creator {cg.creator_id}"
        else:
            sym = self.sym_idle
            status_lbl = "IDLE"
            c_idx_str = "—"

        lines.append(f"  Status          {sym} {status_lbl}")
        lines.append(f"  Current         {c_idx_str}")
        lines.append(f"  Completed       {cg.completed_count}")
        lines.append(f"  Peak Active     {snap.peak_chatgpt_active} / 1")
        return "\n".join(lines)

    def render_summary_to_string(self) -> str:
        """Render live numeric metrics summary as a plain string."""
        snap = self.state.snapshot()
        b_single = self.border_single * 60
        b_double = self.border_double * 60

        now = time.perf_counter()
        elapsed_total = (snap.run_ended_at or now) - snap.run_started_at
        mins, secs = divmod(int(elapsed_total), 60)
        runtime_str = f"{mins:02d}:{secs:02d}"

        lines = [
            b_single,
            "SUMMARY",
            b_single,
            "",
            f"  Completed       {snap.completed_count} / {snap.total_creators}",
            f"  Gemini          {snap.gemini_success_count}",
            f"  ChatGPT         {snap.chatgpt_success_count}",
            f"  Failed          {snap.failed_count}",
            "",
            f"  QA              {snap.qa_success_count}",
            f"  N.8             {snap.n8_success_count}",
            f"  N.9 Drafts      {snap.n9_drafts_count}",
            "",
            f"  Runtime         {runtime_str}",
            "",
            b_double,
        ]
        return "\n".join(lines)

    def render_snapshot_to_string(self) -> str:
        """Render the complete consolidated live dashboard snapshot as a plain string."""
        sections = [
            self.render_header_to_string(),
            "",
            self.render_progress_to_string(),
            "",
            self.render_gemini_pool_to_string(),
            "",
            self.render_chatgpt_fallback_to_string(),
            "",
            self.render_summary_to_string(),
        ]
        return "\n".join(sections)

    def render_final_summary_to_string(
        self,
        drafting_account: Optional[str] = None,
        status_override: Optional[str] = None,
    ) -> str:
        """Render the clean, minimal authoritative final completion result card as a plain string."""
        from modules.config import TITAN_EMAIL

        snap = self.state.snapshot()
        account = drafting_account or snap.drafting_account or TITAN_EMAIL or "afsar@aithumbnailstudio.in"

        now = time.perf_counter()
        elapsed_total = (snap.run_ended_at or now) - snap.run_started_at

        # Collect failed creators with channel name and reason (excluding public figure reviews)
        failed_creators: List[Tuple[str, str]] = []
        for vid in snap.creator_order:
            item = snap.creators.get(vid)
            if item and item.state == "FAILED" and not ("PUBLIC_FIGURE" in (item.error_message or "")):
                name = item.channel_name or "Unknown Creator"
                reason = item.error_message or "Pipeline execution failed"
                failed_creators.append((name, reason))

        # Check if failed_count > len(failed_creators) due to anonymous failure
        if snap.failed_count > len(failed_creators):
            for _ in range(snap.failed_count - len(failed_creators)):
                failed_creators.append(("Unknown Creator", "Pipeline execution failed"))

        return build_final_summary_text(
            drafting_account=account,
            total_creators=snap.total_creators,
            completed_count=snap.completed_count,
            failed_count=snap.failed_count,
            drafts_created_count=snap.n9_drafts_count,
            duration_seconds=elapsed_total,
            failed_creators=failed_creators if failed_creators else None,
            status=status_override,
            use_ascii=self.use_ascii_symbols,
        )

    def render_final_summary(self) -> None:
        """Print the authoritative final summary card upon completion."""
        summary_text = self.render_final_summary_to_string()
        self._safe_print(summary_text)

    def _safe_print(self, text: str) -> None:
        try:
            sys.stdout.write(text + "\n")
            sys.stdout.flush()
        except Exception:
            try:
                ascii_text = text.encode("ascii", errors="replace").decode("ascii")
                sys.stdout.write(ascii_text + "\n")
                sys.stdout.flush()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Global Singleton Accessor
# ---------------------------------------------------------------------------
_GLOBAL_CMD_UI: Optional[ProductionCmdUI] = None
_CMD_UI_LOCK = threading.Lock()


def get_production_cmd_ui(total_creators: int = 10) -> ProductionCmdUI:
    """Retrieve or initialize global singleton ProductionCmdUI."""
    global _GLOBAL_CMD_UI
    with _CMD_UI_LOCK:
        if _GLOBAL_CMD_UI is None:
            _GLOBAL_CMD_UI = ProductionCmdUI(total_creators=total_creators)
        elif total_creators > 0 and _GLOBAL_CMD_UI.total_creators != total_creators and not _GLOBAL_CMD_UI.is_running:
            _GLOBAL_CMD_UI.total_creators = total_creators
        return _GLOBAL_CMD_UI


def reset_production_cmd_ui(total_creators: int = 10, use_ascii_symbols: Optional[bool] = None) -> ProductionCmdUI:
    """Reset global singleton ProductionCmdUI for a new run."""
    global _GLOBAL_CMD_UI
    with _CMD_UI_LOCK:
        if _GLOBAL_CMD_UI is not None:
            _GLOBAL_CMD_UI.stop()
        _GLOBAL_CMD_UI = ProductionCmdUI(
            total_creators=total_creators,
            use_ascii_symbols=use_ascii_symbols,
        )
        return _GLOBAL_CMD_UI
