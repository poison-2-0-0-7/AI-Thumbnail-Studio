"""
modules/email_searcher_portal/workflow.py
=========================================
Production Email Searcher Workflow Orchestrator:
Automated Discovery → Email Searcher Portal → Final Contact Gate.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from loguru import logger

from modules.config import DEFAULT_CSV_PATH
from modules.email_searcher_portal.models import (
    EmailSearcherItem,
    EmailSearcherQueueSummary,
    EmailSearcherStatus,
)
from modules.email_searcher_portal.queue_manager import (
    DEFAULT_EMAIL_SEARCHER_QUEUE_PATH,
    EmailSearcherQueueManager,
)
import concurrent.futures
from modules.stage0_lead_ingestion import (
    ContactState,
    Stage0IngestionResult,
    process_lead_stage0,
)


def run_automated_discovery_phase(
    cohort: List[Dict[str, Any]],
    force_refresh: bool = False,
    max_workers: Optional[int] = None,
    cache_dir: Optional[Path] = None,
) -> Tuple[List[Stage0IngestionResult], List[EmailSearcherItem]]:
    """
    Executes Stage 0 automated contact discovery across the cohort using 12 concurrent workers.

    Returns:
        (all_results, unresolved_items)
    """
    from modules.production_cmd_ui import (
        print_email_discovery_start,
        format_email_discovery_progress,
        print_email_discovery_complete,
    )

    logger.info("[TAI] AUTOMATED_EMAIL_DISCOVERY_STARTED")
    logger.info("[LIFECYCLE] event=AUTOMATED_EMAIL_DISCOVERY_STARTED")

    workers = max(1, max_workers) if max_workers is not None else min(len(cohort), 12)
    active_workers = min(len(cohort), workers) if len(cohort) > 0 else workers
    print_email_discovery_start(len(cohort), active_workers=active_workers)

    t0 = time.perf_counter()

    if len(cohort) <= 1 or workers == 1:
        all_results = []
        for c in cohort:
            try:
                all_results.append(process_lead_stage0(c, cache_dir=cache_dir, force_refresh=force_refresh))
            except Exception as exc:
                vid = str(c.get("video_id", ""))
                name = str(c.get("creator_name") or c.get("uploader") or "Unknown Creator")
                logger.error(f"[STAGE0][ERROR] {name} ({vid}): {exc}")
                all_results.append(Stage0IngestionResult(
                    video_id=vid,
                    video_url=str(c.get("video_url", f"https://www.youtube.com/watch?v={vid}")),
                    creator_name=name,
                    contact_state=ContactState.DISCOVERY_ERROR,
                    can_proceed_to_production=False,
                    error_message=str(exc),
                    rejection_reason=f"Discovery exception: {exc}",
                ))
    else:
        all_results: List[Stage0IngestionResult] = [None] * len(cohort)  # type: ignore[list-item]
        completed_count = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(cohort), workers)) as executor:
            future_to_idx = {
                executor.submit(process_lead_stage0, c, cache_dir=cache_dir, force_refresh=force_refresh): idx
                for idx, c in enumerate(cohort)
            }
            for future in concurrent.futures.as_completed(future_to_idx):
                idx = future_to_idx[future]
                try:
                    all_results[idx] = future.result()
                except Exception as exc:
                    c = cohort[idx]
                    vid = str(c.get("video_id", ""))
                    name = str(c.get("creator_name") or c.get("uploader") or "Unknown Creator")
                    logger.error(f"[STAGE0][CONCURRENT_ERROR] {name} ({vid}): {exc}")
                    all_results[idx] = Stage0IngestionResult(
                        video_id=vid,
                        video_url=str(c.get("video_url", f"https://www.youtube.com/watch?v={vid}")),
                        creator_name=name,
                        contact_state=ContactState.DISCOVERY_ERROR,
                        can_proceed_to_production=False,
                        error_message=str(exc),
                        rejection_reason=f"Discovery exception: {exc}",
                    )
                completed_count += 1
                v_count = sum(1 for r in all_results if r and r.contact_state in (ContactState.VERIFIED_EMAIL, ContactState.VERIFIED) and r.effective_email)
                err_count = sum(1 for r in all_results if r and r.contact_state in (ContactState.DISCOVERY_ERROR, ContactState.FAILED_DISCOVERY))
                s_count = completed_count - v_count - err_count
                curr_active = min(workers, max(1, len(cohort) - completed_count)) if completed_count < len(cohort) else 0

                # Periodic progress output (every ~4 creators or at completion)
                if completed_count == len(cohort) or completed_count % max(1, len(cohort) // 5) == 0:
                    prog_str = format_email_discovery_progress(
                        current=completed_count,
                        total=len(cohort),
                        verified=v_count,
                        skipped_no_email=s_count,
                        active_workers=curr_active,
                        discovery_errors=err_count,
                    )
                    print(prog_str + "\n", flush=True)

    unresolved_items: List[EmailSearcherItem] = []

    for c, res in zip(cohort, all_results):
        v_id = c.get("video_id", "")
        uploader = c.get("uploader") or c.get("creator_name") or "Unknown Creator"

        # Check if email was automatically verified
        if res.contact_state in (ContactState.VERIFIED_EMAIL, ContactState.VERIFIED) and res.effective_email:
            continue

        title = c.get("title", "")
        v_url = c.get("video_url") or res.video_url or f"https://www.youtube.com/watch?v={v_id}"
        c_url = c.get("channel_url") or res.channel_url or f"https://www.youtube.com/watch?v={v_id}"
        niche = c.get("niche", "")

        item = EmailSearcherItem(
            video_id=v_id,
            video_url=v_url,
            channel_name=uploader,
            channel_url=c_url,
            title=title,
            niche=niche,
            contact_state=res.contact_state.value if isinstance(res.contact_state, ContactState) else str(res.contact_state),
            contact_route=res.contact_route,
            alternate_routes=res.alternate_routes or {},
            discovered_website=res.alternate_routes.get("Website Contact Form"),
            social_links={k: v for k, v in (res.alternate_routes or {}).items() if k != "Website Contact Form"},
            sources_checked=res.all_discovery_paths or ["YouTube Metadata", "Public Web"],
            rejection_reason=res.rejection_reason or res.evidence_reason or "No public email found",
            status=EmailSearcherStatus.FAILED_DISCOVERY if res.contact_state in (ContactState.DISCOVERY_ERROR, ContactState.FAILED_DISCOVERY) else EmailSearcherStatus.PENDING,
        )
        unresolved_items.append(item)

    elapsed_sec = time.perf_counter() - t0
    final_v_count = sum(1 for r in all_results if r and r.contact_state in (ContactState.VERIFIED_EMAIL, ContactState.VERIFIED) and r.effective_email)
    final_err_count = sum(1 for r in all_results if r and r.contact_state in (ContactState.DISCOVERY_ERROR, ContactState.FAILED_DISCOVERY))
    final_s_count = len(cohort) - final_v_count - final_err_count

    logger.info("[TAI] AUTOMATED_EMAIL_DISCOVERY_COMPLETE")
    logger.info(f"[TAI] SKIPPED_NO_EMAIL_COUNT={final_s_count}")
    logger.info(f"[TAI] DISCOVERY_ERROR_COUNT={final_err_count}")
    logger.info(
        f"[LIFECYCLE] event=AUTOMATED_EMAIL_DISCOVERY_COMPLETE "
        f"total={len(cohort)} verified={final_v_count} skipped={final_s_count} discovery_errors={final_err_count}"
    )

    print_email_discovery_complete(
        total=len(cohort),
        verified=final_v_count,
        skipped_no_email=final_s_count,
        discovery_errors=final_err_count,
        elapsed_sec=elapsed_sec,
    )

    return all_results, unresolved_items


def print_email_discovery_summary(verified_count: int, unresolved_count: int) -> None:
    """Prints terminal summary conforming to production specification."""
    print("\n" + "=" * 40)
    print("EMAIL DISCOVERY COMPLETE".center(40).rstrip())
    print("=" * 40)
    print(f"Verified Emails      : {verified_count}")
    print(f"Skipped — No Email   : {unresolved_count}")
    print("=" * 40 + "\n", flush=True)


def run_email_searcher_workflow(
    cohort: List[Dict[str, Any]],
    headless: bool = True,
    auto_open_portal: bool = False,
    no_gui: bool = True,
    queue_manager: Optional[EmailSearcherQueueManager] = None,
    csv_path: Optional[Path] = None,
    force_refresh: bool = False,
    max_workers: Optional[int] = None,
    cache_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Executes the streamlined production Email Searcher workflow:
    1. Automated Email Discovery (12 concurrent workers)
    2. Zero Manual Workspace (Streamlined Production: only VERIFIED_EMAIL proceed, all others SKIPPED)
    3. Final Contact Gate Evaluation

    Returns consolidated pipeline readiness payload.
    """
    from modules.production_cmd_ui import print_contact_verification_complete

    qm = queue_manager

    # Step 1: Automated Email Discovery
    discovery_results, unresolved_items = run_automated_discovery_phase(
        cohort,
        force_refresh=force_refresh,
        max_workers=max_workers,
        cache_dir=cache_dir,
    )

    # Populate queue manager with items if available
    for item in unresolved_items:
        if qm:
            qm.add_or_update_item(item)

    unresolved_vids = {it.video_id for it in unresolved_items}
    if qm and hasattr(qm, "set_active_cohort"):
        qm.set_active_cohort(unresolved_vids)

    # Step 2: Final Contact Gate Evaluation (Zero manual UI popups in production flow)
    logger.info("[LIFECYCLE] event=FINAL_CONTACT_GATE_EVALUATION")
    final_admitted_creators: List[Dict[str, Any]] = []
    final_excluded_creators: List[Dict[str, Any]] = []
    contact_review_list: List[Dict[str, Any]] = []

    for c in cohort:
        v_id = c["video_id"]
        # Check queue manager for pre-existing verified decision (e.g. queue testing)
        q_item = qm.get_item(v_id) if qm else None
        if q_item and q_item.status == EmailSearcherStatus.MANUALLY_VERIFIED and q_item.manual_email:
            c_copy = dict(c)
            c_copy["email"] = q_item.manual_email
            c_copy["contact_state"] = ContactState.MANUALLY_VERIFIED_EMAIL.value
            c_copy["contact_route"] = "MANUAL_EMAIL"
            c_copy["can_proceed_to_production"] = True
            c_copy["discovery_path"] = f"Manual Verification ({q_item.manual_source or 'Manual'}) → Email"
            c_copy["evidence_reason"] = q_item.manual_evidence or "Manually verified"
            final_admitted_creators.append(c_copy)
            continue
        elif q_item and q_item.status == EmailSearcherStatus.NO_PUBLIC_EMAIL:
            c_copy = dict(c)
            c_copy["contact_state"] = ContactState.NO_PUBLIC_EMAIL.value
            c_copy["can_proceed_to_production"] = False
            c_copy["rejection_reason"] = "Operator marked NO_PUBLIC_EMAIL"
            final_excluded_creators.append(c_copy)
            contact_review_list.append(c_copy)
            continue

        # Check automated discovery result
        disc_match = next((r for r in discovery_results if r.video_id == v_id), None)
        if (
            disc_match
            and disc_match.contact_state in (ContactState.VERIFIED_EMAIL, ContactState.VERIFIED)
            and disc_match.effective_email
        ):
            c_copy = dict(c)
            c_copy["email"] = disc_match.effective_email
            c_copy["contact_state"] = ContactState.VERIFIED_EMAIL.value
            c_copy["contact_route"] = "EMAIL"
            c_copy["can_proceed_to_production"] = True
            c_copy["discovery_path"] = disc_match.discovery_path
            c_copy["evidence_reason"] = disc_match.evidence_reason
            final_admitted_creators.append(c_copy)
        else:
            c_copy = dict(c)
            if disc_match and disc_match.contact_state in (ContactState.DISCOVERY_ERROR, ContactState.FAILED_DISCOVERY):
                c_state = ContactState.DISCOVERY_ERROR.value
                r_reason = disc_match.rejection_reason or disc_match.error_message or "Discovery technical failure"
                c_copy["error_reason"] = disc_match.evidence_reason or "DISCOVERY_ERROR"
            else:
                c_state = ContactState.SKIPPED_NO_EMAIL.value
                r_reason = disc_match.rejection_reason if disc_match else "No public email found"

            c_copy["contact_state"] = c_state
            c_copy["can_proceed_to_production"] = False
            c_copy["contact_route"] = disc_match.contact_route if disc_match else None
            c_copy["alternate_routes"] = disc_match.alternate_routes if disc_match else {}
            c_copy["rejection_reason"] = r_reason
            final_excluded_creators.append(c_copy)
            contact_review_list.append(c_copy)

    discovery_error_count = sum(
        1 for c in final_excluded_creators
        if c.get("contact_state") in (ContactState.DISCOVERY_ERROR.value, ContactState.FAILED_DISCOVERY.value)
    )
    no_email_count = sum(
        1 for c in final_excluded_creators
        if c.get("contact_state") in (ContactState.SKIPPED_NO_EMAIL.value, ContactState.NO_PUBLIC_CONTACT.value, ContactState.NO_PUBLIC_EMAIL.value)
    )

    logger.info(
        f"[LIFECYCLE] event=FINAL_CONTACT_GATE_COMPLETE "
        f"admitted={len(final_admitted_creators)} excluded={len(final_excluded_creators)} "
        f"discovery_errors={discovery_error_count} no_email={no_email_count}"
    )

    print_contact_verification_complete(
        ready_for_thumbnails=len(final_admitted_creators),
        no_public_email=no_email_count,
        discovery_errors=discovery_error_count,
    )

    return {
        "status": "success",
        "total_creators": len(cohort),
        "admitted_count": len(final_admitted_creators),
        "excluded_count": len(final_excluded_creators),
        "verified_count": len(final_admitted_creators),
        "no_public_email_count": no_email_count,
        "discovery_errors_count": discovery_error_count,
        "admitted_creators": final_admitted_creators,
        "excluded_creators": final_excluded_creators,
        "contact_review_creators": contact_review_list,
        "unresolved_items_count": len(unresolved_items),
        "skipped_count": no_email_count,
        "queue_summary": qm.get_summary() if qm else None,
    }
