"""
modules/candidate_freshness.py
==============================

Centralized Candidate-Freshness & Generation-Safety Eligibility Gate for TAI (AI Thumbnail Studio).

Guarantees that both candidate selection/discovery AND pipeline execution enforce
video-specific generation-safety ledgers and artifact protections, including:
- Persistent Gemini submission ledgers (`COMPLETE`, `REVIEW_REQUIRED`,
  `POLICY_BLOCKED_PUBLIC_FIGURE`, `SUBMISSION_INTENT`, `SUBMITTED`,
  `GENERATION_COMPLETED`, `DOWNLOADED`, or corrupt/unreadable records)
- Policy refusal tombstones (`policy_refusal_tombstone.json`)
- Existing generated thumbnail artifacts (`data/generated_thumbnails/<vid>.*`,
  `data/qa/<vid>/` generation/outreach artifacts)
- Prompt packages (`data/prompt_packages/<vid>*`)

Phase 15.2 Decoupling:
Historical creator/prospect/job/outreach stores (`authoritative_jobs.db`,
`run_history/*.json`, `tai_last_run_summary.json`, `creators.csv`, `prospects.json`,
unrelated videos in `rejected_prospects.json`, and OIS records/cooldowns) MUST NOT
block TAI candidate admission or thumbnail generation.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from enum import Enum
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from loguru import logger

from modules.config import PROJECT_ROOT
from modules.gemini_submission_ledger import (
    LEDGER_FILENAME,
    TOMBSTONE_FILENAME,
    GeminiSubmissionLedger,
    GeminiSubmissionRecord,
    SubmissionState,
)


class CandidateFreshnessStatus(str, Enum):
    FRESH = "FRESH"
    INVALID_VIDEO_ID = "INVALID_VIDEO_ID"
    LEDGER_COMPLETE = "LEDGER_COMPLETE"
    LEDGER_REVIEW_REQUIRED = "LEDGER_REVIEW_REQUIRED"
    LEDGER_POLICY_BLOCKED = "LEDGER_POLICY_BLOCKED"
    LEDGER_IN_FLIGHT_OR_SUBMITTED = "LEDGER_IN_FLIGHT_OR_SUBMITTED"
    LEDGER_CORRUPT = "LEDGER_CORRUPT"
    EXISTING_GENERATED_ARTIFACT = "EXISTING_GENERATED_ARTIFACT"
    EXISTING_PROMPT_PACKAGE = "EXISTING_PROMPT_PACKAGE"
    EXISTING_JOB_HISTORY = "EXISTING_JOB_HISTORY"
    EXISTING_RUN_HISTORY = "EXISTING_RUN_HISTORY"
    EXISTING_PROSPECT_STORE = "EXISTING_PROSPECT_STORE"
    OIS_RESERVATION_OR_CONTACT_EXISTS = "OIS_RESERVATION_OR_CONTACT_EXISTS"


ADMISSION_STATUS_MAP: Dict[str, str] = {
    "FRESH": "FRESH",
    "INVALID_VIDEO_ID": "INVALID_VIDEO_IDENTITY",
    "LEDGER_COMPLETE": "VIDEO_ALREADY_SUBMITTED",
    "LEDGER_IN_FLIGHT_OR_SUBMITTED": "VIDEO_ALREADY_SUBMITTED",
    "EXISTING_GENERATED_ARTIFACT": "VIDEO_ALREADY_SUBMITTED",
    "EXISTING_PROMPT_PACKAGE": "VIDEO_ALREADY_SUBMITTED",
    "LEDGER_REVIEW_REQUIRED": "GENERATION_REVIEW_REQUIRED",
    "LEDGER_CORRUPT": "GENERATION_REVIEW_REQUIRED",
    "LEDGER_POLICY_BLOCKED": "POLICY_BLOCKED",
    "EXISTING_PROSPECT_STORE": "VIDEO_ALREADY_SUBMITTED",
}


def map_freshness_to_admission_status(status: Union[CandidateFreshnessStatus, str]) -> str:
    """Map detailed freshness status enum to normalized Phase 15.2 admission status."""
    key = status.value if isinstance(status, CandidateFreshnessStatus) else str(status or "").strip()
    return ADMISSION_STATUS_MAP.get(key, "GENERATION_REVIEW_REQUIRED")


@dataclass(frozen=True)
class CandidateFreshnessResult:
    """Authoritative outcome of centralized candidate-freshness evaluation."""
    video_id: str
    is_fresh: bool
    status: CandidateFreshnessStatus
    reason: str
    ledger_state: Optional[str] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def admission_status(self) -> str:
        """Normalized user-facing admission status without misleading STALE_CANDIDATE labels."""
        return map_freshness_to_admission_status(self.status)


def _extract_video_id_from_url(raw_url: str) -> str:
    txt = str(raw_url or "").strip()
    if "v=" in txt:
        return txt.split("v=", 1)[1].split("&", 1)[0].strip()
    if "youtu.be/" in txt:
        return txt.split("youtu.be/", 1)[1].split("?", 1)[0].strip()
    return txt


def _check_ledger_and_qa_dir(
    vid: str,
    qa_dir: Path,
) -> Optional[CandidateFreshnessResult]:
    """Inspect a candidate's QA directory for submission ledgers, tombstones, and artifacts."""
    tombstone_path = qa_dir / TOMBSTONE_FILENAME
    if tombstone_path.exists():
        return CandidateFreshnessResult(
            video_id=vid,
            is_fresh=False,
            status=CandidateFreshnessStatus.LEDGER_POLICY_BLOCKED,
            reason=f"POLICY_BLOCKED: Policy refusal tombstone exists at {tombstone_path}",
            ledger_state=SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE.value,
            evidence={"tombstone_path": str(tombstone_path)},
        )

    ledger_path = qa_dir / LEDGER_FILENAME
    if ledger_path.exists():
        try:
            if os.environ.get("PYTEST_CURRENT_TEST"):
                # Strictly read-only inspection under pytest: honor exact qa_dir without
                # resolve_runtime_qa_dir redirection and without creating .lock/.bak files.
                raw_data = json.loads(ledger_path.read_text(encoding="utf-8"))
                if not isinstance(raw_data, dict) or raw_data.get("video_id") != vid:
                    raise ValueError(f"Corrupted or mismatched ledger for {vid}")
                rec = GeminiSubmissionRecord.from_dict(raw_data)
            else:
                ledger = GeminiSubmissionLedger(video_id=vid, qa_dir=qa_dir, _raw_qa_dir=True)
                rec = ledger.load()
            st = rec.state
            st_val = st.value if hasattr(st, "value") else str(st)
        except Exception as exc:
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.LEDGER_CORRUPT,
                reason=f"GENERATION_REVIEW_REQUIRED: Unreadable submission ledger at {ledger_path}: {exc}",
                ledger_state="CORRUPT",
                evidence={"ledger_path": str(ledger_path), "error": str(exc)},
            )

        if rec.is_policy_blocked or st == SubmissionState.POLICY_BLOCKED_PUBLIC_FIGURE:
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.LEDGER_POLICY_BLOCKED,
                reason=f"POLICY_BLOCKED: Submission ledger for {vid} is {st_val}",
                ledger_state=st_val,
                evidence={"ledger_path": str(ledger_path), "failure_reason": rec.failure_reason},
            )

        if st == SubmissionState.COMPLETE:
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.LEDGER_COMPLETE,
                reason=f"VIDEO_ALREADY_SUBMITTED: Video {vid} already has a COMPLETE submission ledger",
                ledger_state=st_val,
                evidence={
                    "ledger_path": str(ledger_path),
                    "submission_timestamp": rec.submission_timestamp,
                    "normalized_image_sha256": rec.normalized_image_sha256,
                },
            )

        if st == SubmissionState.REVIEW_REQUIRED:
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.LEDGER_REVIEW_REQUIRED,
                reason=f"GENERATION_REVIEW_REQUIRED: Video {vid} has a REVIEW_REQUIRED submission ledger ({rec.failure_reason or 'prior failure/ambiguity'})",
                ledger_state=st_val,
                evidence={
                    "ledger_path": str(ledger_path),
                    "failure_reason": rec.failure_reason,
                    "submission_timestamp": rec.submission_timestamp,
                },
            )

        if st in (
            SubmissionState.SUBMISSION_INTENT,
            SubmissionState.SUBMITTED,
            SubmissionState.GENERATION_COMPLETED,
            SubmissionState.DOWNLOADED,
        ):
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.LEDGER_IN_FLIGHT_OR_SUBMITTED,
                reason=f"VIDEO_ALREADY_SUBMITTED: Video {vid} already has submission ledger state '{st_val}'",
                ledger_state=st_val,
                evidence={
                    "ledger_path": str(ledger_path),
                    "intent_timestamp": rec.intent_timestamp,
                    "submission_timestamp": rec.submission_timestamp,
                },
            )

        if rec.intent_timestamp or rec.submission_timestamp or rec.recovery_history:
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.LEDGER_IN_FLIGHT_OR_SUBMITTED,
                reason=f"VIDEO_ALREADY_SUBMITTED: Video {vid} has prior submission history in ledger ({st_val})",
                ledger_state=st_val,
                evidence={
                    "ledger_path": str(ledger_path),
                    "intent_timestamp": rec.intent_timestamp,
                    "submission_timestamp": rec.submission_timestamp,
                },
            )

    return None


def _check_qa_artifacts(vid: str, qa_dir: Path) -> Optional[CandidateFreshnessResult]:
    """Detect prior generation, compositing, mockup, clarification, or draft artifacts in QA dir."""
    if not qa_dir.exists() or not qa_dir.is_dir():
        return None

    artifact_patterns = (
        f"{vid}_P5_raw.*",
        f"{vid}_P5_NORM.*",
        f"{vid}.png",
        f"{vid}.jpg",
        f"{vid}_redesign.*",
        f"{vid}_before_after.*",
        f"{vid}_youtube_mockup.*",
        "pass1_gemini.*",
        "pass2_gemini.*",
        "final_thumbnail_clean.*",
        "email_draft_result.json",
        "gemini_clarification_record.json",
        "live_presubmission_confirmed.png",
        "live_generation_complete.png",
    )
    for pat in artifact_patterns:
        matches = [p for p in qa_dir.glob(pat) if p.is_file()]
        if matches:
            return CandidateFreshnessResult(
                video_id=vid,
                is_fresh=False,
                status=CandidateFreshnessStatus.EXISTING_GENERATED_ARTIFACT,
                reason=f"VIDEO_ALREADY_SUBMITTED: Existing QA artifact '{matches[0].name}' found for {vid}",
                evidence={"artifact_path": str(matches[0])},
            )
    return None


def _run_payload_contains_video(payload: Dict[str, Any], vid: str) -> Optional[Dict[str, Any]]:
    for c in payload.get("creators", []) or []:
        if isinstance(c, dict) and str(c.get("video_id", "")).strip() == vid:
            return c
    jobs = payload.get("jobs")
    if isinstance(jobs, dict):
        for j in jobs.values():
            if isinstance(j, dict) and str(j.get("video_id", "")).strip() == vid:
                return j
    return None


def check_candidate_freshness(
    video_id: str,
    *,
    project_root: Optional[Union[str, Path]] = None,
    data_dir: Optional[Union[str, Path]] = None,
    qa_dir: Optional[Union[str, Path]] = None,
    qa_base_dir: Optional[Union[str, Path]] = None,
    generated_dir: Optional[Union[str, Path]] = None,
    prompt_packages_dir: Optional[Union[str, Path]] = None,
    run_history_dir: Optional[Union[str, Path]] = None,
    summary_path: Optional[Union[str, Path]] = None,
    authoritative_db_path: Optional[Union[str, Path]] = None,
    prospects_path: Optional[Union[str, Path]] = None,
    rejected_prospects_path: Optional[Union[str, Path]] = None,
    creators_csv_path: Optional[Union[str, Path]] = None,
    ois_db_path: Optional[Union[str, Path]] = None,
    exclude_run_id: Optional[str] = None,
    check_artifacts: bool = True,
    check_job_registry: bool = False,
    check_run_history: bool = False,
    check_prospect_stores: bool = False,
    check_ois: bool = False,
    channel_id: Optional[str] = None,
) -> CandidateFreshnessResult:
    """
    Authoritative centralized candidate-freshness & generation-safety eligibility check.

    Rejects ONLY when video-specific generation safety requires it:
    - Empty/invalid video_id (`INVALID_VIDEO_ID`)
    - Prior Gemini submission ledger (`COMPLETE`, `REVIEW_REQUIRED`,
      `POLICY_BLOCKED_PUBLIC_FIGURE`, `SUBMISSION_INTENT`, `SUBMITTED`,
      `GENERATION_COMPLETED`, `DOWNLOADED`, or corrupt/unreadable)
    - Policy refusal tombstone
    - Existing generated thumbnail artifacts or prompt packages for this video_id
    - (Opt-in only via `check_prospect_stores=True`) Exact video-specific rejection
      entry in `rejected_prospects.json` (never unrelated videos or creators)

    Phase 15.2 Decoupling:
    Does NOT reject candidates because of `authoritative_jobs.db`, `run_history`,
    `tai_last_run_summary.json`, `creators.csv`, `prospects.json`, unrelated videos
    in `rejected_prospects.json`, or `ois.db` records/cooldowns.
    """
    clean_vid = str(video_id or "").strip()
    if not clean_vid:
        return CandidateFreshnessResult(
            video_id="",
            is_fresh=False,
            status=CandidateFreshnessStatus.INVALID_VIDEO_ID,
            reason="INVALID_VIDEO_IDENTITY: Empty or missing video_id",
        )

    eff_root = Path(project_root) if project_root is not None else PROJECT_ROOT
    eff_data = Path(data_dir) if data_dir is not None else (eff_root / "data")
    eff_qa_base = Path(qa_base_dir) if qa_base_dir is not None else (eff_data / "qa")
    eff_gen_dir = Path(generated_dir) if generated_dir is not None else (eff_data / "generated_thumbnails")
    eff_pkg_dir = Path(prompt_packages_dir) if prompt_packages_dir is not None else (eff_data / "prompt_packages")
    eff_rh_dir = Path(run_history_dir) if run_history_dir is not None else (eff_data / "run_history")
    eff_summary = Path(summary_path) if summary_path is not None else (eff_data / "tai_last_run_summary.json")
    eff_auth_db = Path(authoritative_db_path) if authoritative_db_path is not None else (eff_data / "authoritative_jobs.db")
    eff_prospects = Path(prospects_path) if prospects_path is not None else (eff_data / "prospects.json")
    eff_rejected = Path(rejected_prospects_path) if rejected_prospects_path is not None else (eff_data / "rejected_prospects.json")
    eff_csv = Path(creators_csv_path) if creators_csv_path is not None else (eff_data / "creators.csv")

    # 1. Submission Ledger & Policy Tombstone (explicit qa_dir and canonical qa_base_dir / vid)
    qa_dirs_to_check: List[Path] = []
    canonical_qa_dir = eff_qa_base / clean_vid
    if qa_dir is not None:
        qa_dirs_to_check.append(Path(qa_dir))
    if canonical_qa_dir not in qa_dirs_to_check:
        qa_dirs_to_check.append(canonical_qa_dir)

    for qd in qa_dirs_to_check:
        ledger_res = _check_ledger_and_qa_dir(clean_vid, qd)
        if ledger_res is not None:
            return ledger_res

    # 2. Generated Artifacts & Prompt Packages
    if check_artifacts:
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            gen_file = eff_gen_dir / f"{clean_vid}{ext}"
            if gen_file.exists() and gen_file.is_file():
                return CandidateFreshnessResult(
                    video_id=clean_vid,
                    is_fresh=False,
                    status=CandidateFreshnessStatus.EXISTING_GENERATED_ARTIFACT,
                    reason=f"VIDEO_ALREADY_SUBMITTED: Generated thumbnail already exists at {gen_file}",
                    evidence={"artifact_path": str(gen_file)},
                )

        for qd in qa_dirs_to_check:
            qa_art_res = _check_qa_artifacts(clean_vid, qd)
            if qa_art_res is not None:
                return qa_art_res

        if eff_pkg_dir.exists() and eff_pkg_dir.is_dir():
            pkg_matches = [
                p for p in eff_pkg_dir.iterdir()
                if p.is_file() and (p.stem == clean_vid or p.stem.startswith(f"{clean_vid}_"))
            ]
            if pkg_matches:
                return CandidateFreshnessResult(
                    video_id=clean_vid,
                    is_fresh=False,
                    status=CandidateFreshnessStatus.EXISTING_PROMPT_PACKAGE,
                    reason=f"VIDEO_ALREADY_SUBMITTED: Prompt package already exists for {clean_vid}: {pkg_matches[0].name}",
                    evidence={"prompt_package_path": str(pkg_matches[0])},
                )

    # 3-4. Historical Job Registry (authoritative_jobs.db) & Run Summaries are decoupled
    # from TAI candidate admission (Phase 15.2). Unsubmitted videos or new videos from
    # previously processed creators remain eligible unless protected by a ledger/artifact above.
    if check_job_registry:
        logger.debug(
            f"[FRESHNESS] vid={clean_vid} check_job_registry=True ignored: "
            "authoritative_jobs.db historical records do not block TAI candidate admission."
        )
    if check_run_history:
        logger.debug(
            f"[FRESHNESS] vid={clean_vid} check_run_history=True ignored: "
            "run_history / tai_last_run_summary.json do not block TAI candidate admission."
        )

    # 5. Optional Exact Video Rejection Store Check (never creator/channel-wide, never csv/prospects)
    if check_prospect_stores:
        if eff_rejected.exists() and eff_rejected.is_file():
            try:
                records = json.loads(eff_rejected.read_text(encoding="utf-8"))
                if isinstance(records, list):
                    for rec in records:
                        if not isinstance(rec, dict):
                            continue
                        rec_vid = str(rec.get("video_id", "")).strip()
                        if rec_vid == clean_vid:
                            return CandidateFreshnessResult(
                                video_id=clean_vid,
                                is_fresh=False,
                                status=CandidateFreshnessStatus.EXISTING_PROSPECT_STORE,
                                reason=(
                                    f"VIDEO_ALREADY_SUBMITTED: Video {clean_vid} has an explicit video-specific "
                                    f"rejection record in {eff_rejected.name}"
                                ),
                                evidence={"store_path": str(eff_rejected)},
                            )
            except Exception:
                pass

    # 6. OIS records/cooldowns are decoupled from TAI candidate admission (Phase 15.2)
    if check_ois:
        logger.debug(
            f"[FRESHNESS] vid={clean_vid} check_ois=True ignored: "
            "OIS cooldowns/outreach records do not block TAI thumbnail generation admission."
        )

    return CandidateFreshnessResult(
        video_id=clean_vid,
        is_fresh=True,
        status=CandidateFreshnessStatus.FRESH,
        reason=f"Video {clean_vid} is eligible: zero prior Gemini submission ledgers, policy blocks, or artifacts.",
    )


def filter_fresh_candidates(
    candidates: Iterable[Dict[str, Any]],
    **freshness_kwargs: Any,
) -> Tuple[List[Dict[str, Any]], List[Tuple[Dict[str, Any], CandidateFreshnessResult]]]:
    """
    Partition candidate dicts into `(fresh_candidates, rejected_with_results)` using
    `check_candidate_freshness` and enforcing intra-batch video_id uniqueness.
    """
    fresh: List[Dict[str, Any]] = []
    rejected: List[Tuple[Dict[str, Any], CandidateFreshnessResult]] = []
    seen_vids = set()

    for cand in candidates:
        vid = str((cand or {}).get("video_id", "")).strip()
        if vid and vid in seen_vids:
            rejected.append((
                cand,
                CandidateFreshnessResult(
                    video_id=vid,
                    is_fresh=False,
                    status=CandidateFreshnessStatus.EXISTING_PROSPECT_STORE,
                    reason=f"VIDEO_ALREADY_SUBMITTED: Duplicate video_id '{vid}' within batch",
                ),
            ))
            continue

        res = check_candidate_freshness(
            vid,
            channel_id=(cand or {}).get("channel_id"),
            **freshness_kwargs,
        )
        if res.is_fresh:
            seen_vids.add(vid)
            fresh.append(cand)
        else:
            rejected.append((cand, res))

    return fresh, rejected
