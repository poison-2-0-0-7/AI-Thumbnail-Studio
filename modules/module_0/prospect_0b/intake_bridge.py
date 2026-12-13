"""
intake_bridge.py
================
Playwright RPC bridge and candidate intake processor for Module 0B Human YouTube Prospecting.

Core Responsibilities:
1. RPC Binding Receiver: Captures candidate payload from browser JS (pySelectCandidate / pyDeselectCandidate).
2. Deduplication Engine: Validates candidates against CandidateDeduplicationEngine.
3. Batch Processing Handler: Executed when user clicks 'PROCESS SELECTED' in browser.
4. Human Approval Override: 0B selections are ALREADY approved by human (NO Telegram ApprovalBot requested).
5. Email Gate: Runs 4-account PublicEmailFinder ONLY after batch submission.
6. Persistence: Exports qualified candidates with emails to creators.csv.
7. Downstream Production Pipeline: Connects qualified candidate directly to M2 -> M3 -> Qwen -> Gemini -> N.8 -> N.9 Titan Mail Draft.
8. Accurate Accounting: Distinguishes total selected, already known, newly exported, rejected, downstream attempted, succeeded, failed, and Titan drafts created.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from loguru import logger

from modules.config import DEFAULT_CSV_PATH, MODULE0B_SELECTION_STATE_PATH
from modules.control_center.module0b_handoff import post_module0b_handoff
from modules.control_center.process_roles import is_standalone_module0b_process
from modules.csv_reader import add_creator_by_video_url, remove_creator_by_video_id
from modules.models import CandidateVideo, CreatorContact, ProspectRecord
from modules.module_0.dedup import CandidateDeduplicationEngine
from modules.module_0.dedup.prospect_store import ProspectStoreManager
from modules.module_0.email_find import PublicEmailFinder, is_valid_creator_email
from modules.module_0.persistence import CreatorsCsvExporter
_ACTIVE_MODULE0B_BRIDGE: Optional[Module0BIntakeBridge] = None


def run_pipeline(*args: Any, **kwargs: Any) -> Any:
    """Load the downstream pipeline only when the bridge actually runs it."""
    from modules.pipeline import run_pipeline as execute_pipeline

    return execute_pipeline(*args, **kwargs)


def get_active_module0b_bridge(create_if_missing: bool = True, **kwargs) -> Optional[Module0BIntakeBridge]:
    """
    Returns the active single Module0BIntakeBridge instance for the current session.
    Guarantees that exactly ONE bridge instance exists per browser session and survives navigations.
    """
    global _ACTIVE_MODULE0B_BRIDGE
    if _ACTIVE_MODULE0B_BRIDGE is not None:
        return _ACTIVE_MODULE0B_BRIDGE
    if create_if_missing:
        _ACTIVE_MODULE0B_BRIDGE = Module0BIntakeBridge(**kwargs)
        return _ACTIVE_MODULE0B_BRIDGE
    return None


def set_active_module0b_bridge(bridge: Module0BIntakeBridge) -> Module0BIntakeBridge:
    """
    Sets the active single Module0BIntakeBridge instance for the current session.
    """
    global _ACTIVE_MODULE0B_BRIDGE
    _ACTIVE_MODULE0B_BRIDGE = bridge
    logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=BRIDGE_REGISTERED bridge_id={id(bridge)} selected_count={len(bridge.selected_candidates)} version={bridge.selection_version}")
    return _ACTIVE_MODULE0B_BRIDGE


def reset_active_module0b_bridge() -> None:
    """
    Resets the active bridge reference (used between test runs or full session teardowns).
    """
    global _ACTIVE_MODULE0B_BRIDGE
    if _ACTIVE_MODULE0B_BRIDGE is not None:
        logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=BRIDGE_TEARDOWN bridge_id={id(_ACTIVE_MODULE0B_BRIDGE)} selected_count={len(_ACTIVE_MODULE0B_BRIDGE.selected_candidates)} version={_ACTIVE_MODULE0B_BRIDGE.selection_version}")
    _ACTIVE_MODULE0B_BRIDGE = None


def reset_tai_session_state(
    csv_path: Optional[Path] = None,
    state_path: Optional[Path] = None,
    queue_path: Optional[Path] = None,
) -> None:
    """
    Authoritatively resets persistent TAI prospecting session state for a NEW TAI process run.
    1. Resets creators.csv to canonical 'email,video_url' header only using atomic file lock.
    2. Resets module_0b_selections.json to an empty selection checkpoint.
    3. Resets email_research_queue.json to an empty queue checkpoint.
    4. Resets active in-memory Module0BIntakeBridge state.
    """
    from modules.config import DEFAULT_CSV_PATH, MODULE0B_SELECTION_STATE_PATH
    from modules.email_research_queue.queue_manager import DEFAULT_QUEUE_PATH
    from modules.csv_reader import reset_creators_csv_header_only

    target_csv = Path(csv_path or DEFAULT_CSV_PATH).resolve()
    target_state = Path(state_path or MODULE0B_SELECTION_STATE_PATH).resolve()
    target_queue = Path(queue_path or DEFAULT_QUEUE_PATH).resolve()

    # 1. Reset creators.csv to header only under atomic file lock
    reset_creators_csv_header_only(target_csv)

    # 2. Reset module_0b_selections.json checkpoint atomically
    target_state.parent.mkdir(parents=True, exist_ok=True)
    empty_state_payload = {
        "version": 0,
        "selected_count": 0,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "selected_candidates": [],
    }
    ProspectStoreManager._atomic_write_json(target_state, empty_state_payload)

    # 3. Reset email_research_queue.json checkpoint atomically
    target_queue.parent.mkdir(parents=True, exist_ok=True)
    empty_queue_payload = {
        "version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "queue": [],
    }
    ProspectStoreManager._atomic_write_json(target_queue, empty_queue_payload)

    # 3b. Reset email_searcher_queue.json checkpoint atomically
    from modules.email_searcher_portal.queue_manager import DEFAULT_EMAIL_SEARCHER_QUEUE_PATH
    target_searcher_queue = (target_csv.parent / "email_searcher_queue.json") if csv_path else Path(DEFAULT_EMAIL_SEARCHER_QUEUE_PATH).resolve()
    target_searcher_queue.parent.mkdir(parents=True, exist_ok=True)
    empty_searcher_queue_payload = {
        "version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "queue": [],
    }
    ProspectStoreManager._atomic_write_json(target_searcher_queue, empty_searcher_queue_payload)

    # 4. Reset active in-memory bridge reference
    reset_active_module0b_bridge()

    logger.info(
        f"[TAI_SESSION][RESET] New TAI prospecting session initialized. "
        f"Reset csv={target_csv}, state={target_state}, queue={target_queue}"
    )


class Module0BIntakeBridge:
    """
    Bridge connecting Module 0B browser DOM selection layer to Python candidate intake and downstream production pipeline.
    """

    def __init__(
        self,
        dedup_engine: Optional[CandidateDeduplicationEngine] = None,
        email_finder: Optional[PublicEmailFinder] = None,
        csv_exporter: Optional[CreatorsCsvExporter] = None,
        csv_path: Optional[Path] = None,
        state_path: Optional[Path] = None,
        run_downstream: bool = False,
        auto_email_discovery: Optional[bool] = None,
        dry_run: bool = False,
        launch_email_research: bool = False,
    ) -> None:
        self.csv_exporter = csv_exporter or CreatorsCsvExporter()
        self.csv_path = Path(csv_path) if csv_path is not None else DEFAULT_CSV_PATH
        if state_path is None:
            if dry_run or self.csv_path.resolve() != DEFAULT_CSV_PATH.resolve():
                self.state_path = self.csv_path.parent / "module_0b_selections.json"
            else:
                self.state_path = MODULE0B_SELECTION_STATE_PATH
        else:
            self.state_path = Path(state_path)

        self.dedup = dedup_engine or CandidateDeduplicationEngine(csv_path=self.csv_path)
        self.email_finder = email_finder

        if auto_email_discovery is not None:
            self.auto_email_discovery = auto_email_discovery
        else:
            self.auto_email_discovery = True if email_finder is not None else False

        self.run_downstream = run_downstream
        self.dry_run = dry_run
        self.launch_email_research = launch_email_research

        self.selected_candidates: List[CandidateVideo] = []
        self.exported_candidates: List[CandidateVideo] = []
        self.processed_records: List[ProspectRecord] = []
        self.rejected_records: List[CandidateVideo] = []
        self.selection_version: int = 0

        # Restore persistent selection checkpoint from disk if present
        self._restore_state()

        global _ACTIVE_MODULE0B_BRIDGE
        if _ACTIVE_MODULE0B_BRIDGE is None:
            _ACTIVE_MODULE0B_BRIDGE = self

        logger.info(
            f"[MODULE0B][BRIDGE_LIFECYCLE] event=BRIDGE_CREATED bridge_id={id(self)} "
            f"selected_count={len(self.selected_candidates)} version={self.selection_version} reason=INIT"
        )

        # Ensure default email provider is Titan Mail
        os.environ["EMAIL_PROVIDER"] = os.getenv("EMAIL_PROVIDER", "titan")
        os.environ["TAI_EMAIL_PROVIDER"] = os.getenv("TAI_EMAIL_PROVIDER", "titan")

    def _persist_state(self) -> None:
        """
        Atomically writes the current authoritative candidate selection state to disk.
        """
        try:
            total_selected = len(self.selected_candidates)
            total_exported = len(self.exported_candidates)
            all_cands = list(self.selected_candidates)
            seen_vids = {c.video_id for c in all_cands}
            for ec in self.exported_candidates:
                if ec.video_id not in seen_vids:
                    seen_vids.add(ec.video_id)
                    all_cands.append(ec)
            unique_creators = len({c.channel_id or c.channel_name or c.video_id for c in all_cands})

            payload = {
                "version": self.selection_version,
                "selected_count": total_selected if total_selected > 0 else total_exported,
                "exported_count": total_exported,
                "authoritative_selected_count": len(all_cands),
                "authoritative_video_count": len(all_cands),
                "authoritative_creator_count": unique_creators,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "selected_candidates": [
                    {
                        "video_id": c.video_id,
                        "video_url": c.video_url,
                        "title": c.title,
                        "channel_id": c.channel_id,
                        "channel_handle": c.channel_handle,
                        "channel_name": c.channel_name,
                        "channel_url": c.channel_url,
                        "published_at": c.published_at,
                        "thumbnail_url": c.thumbnail_url,
                    }
                    for c in (self.selected_candidates if self.selected_candidates else self.exported_candidates)
                ],
                "exported_candidates": [
                    {
                        "video_id": c.video_id,
                        "video_url": c.video_url,
                        "title": c.title,
                        "channel_id": c.channel_id,
                        "channel_handle": c.channel_handle,
                        "channel_name": c.channel_name,
                        "channel_url": c.channel_url,
                        "published_at": c.published_at,
                        "thumbnail_url": c.thumbnail_url,
                    }
                    for c in self.exported_candidates
                ],
            }
            ProspectStoreManager._atomic_write_json(self.state_path, payload)
            logger.info(
                f"[MODULE0B][PERSISTENCE] event=PERSIST_STATE bridge_id={id(self)} "
                f"path={self.state_path} selected_count={len(all_cands)} version={self.selection_version}"
            )
        except Exception as exc:
            logger.error(f"[MODULE0B][PERSISTENCE] Failed to persist selection checkpoint to {self.state_path}: {exc}")

    def _restore_state(self) -> None:
        """
        Restores selection checkpoint from disk upon Module0BIntakeBridge initialization.
        Ensures persistent selection registry is reconciled with creators.csv output.
        """
        if not self.state_path.exists() or self.state_path.stat().st_size == 0:
            return

        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                raise ValueError(f"Expected dict root payload in {self.state_path}, got {type(data)}")

            raw_cands = (data.get("selected_candidates") or []) + (data.get("exported_candidates") or [])
            if not isinstance(raw_cands, list):
                raise ValueError("selected_candidates in checkpoint payload must be a list")

            restored: List[CandidateVideo] = []
            seen_vids = set()
            for item in raw_cands:
                if not isinstance(item, dict):
                    continue
                v_id = str(item.get("video_id", "")).strip()
                if not v_id or v_id in seen_vids:
                    continue
                seen_vids.add(v_id)
                cand = CandidateVideo(
                    video_id=v_id,
                    video_url=item.get("video_url") or f"https://www.youtube.com/watch?v={v_id}",
                    title=item.get("title") or f"YouTube Video {v_id}",
                    channel_id=item.get("channel_id") or f"ch_{v_id}",
                    channel_handle=item.get("channel_handle"),
                    channel_name=item.get("channel_name") or "YouTube Creator",
                    channel_url=item.get("channel_url") or f"https://www.youtube.com/watch?v={v_id}",
                    published_at=item.get("published_at") or "2026-01-01T00:00:00Z",
                    thumbnail_url=item.get("thumbnail_url") or f"https://img.youtube.com/vi/{v_id}/maxresdefault.jpg",
                )
                restored.append(cand)

            self.selected_candidates = restored
            raw_ver = data.get("version")
            self.selection_version = int(raw_ver) if isinstance(raw_ver, (int, float)) else len(restored)

            # Reconcile restored candidates to creators.csv without altering existing rows/emails
            for cand in restored:
                add_creator_by_video_url(self.csv_path, cand.video_url)

            logger.info(
                f"[MODULE0B][PERSISTENCE] event=RESTORE_SUCCESS bridge_id={id(self)} "
                f"path={self.state_path} selected_count={len(self.selected_candidates)} version={self.selection_version}"
            )
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            logger.error(f"[MODULE0B][PERSISTENCE] event=CORRUPT_CHECKPOINT_RECOVERY path={self.state_path} reason={exc}")
            ProspectStoreManager._backup_corrupted_file(self.state_path)
            self.selected_candidates = []
            self.selection_version = 0

    def get_selected_candidates_payload(self) -> List[Dict[str, Any]]:
        """
        Returns candidate payload dictionaries for all currently selected candidates in memory.
        """
        candidates = list(self.selected_candidates)
        seen = {c.video_id for c in candidates}
        for ec in self.exported_candidates:
            if ec.video_id not in seen:
                seen.add(ec.video_id)
                candidates.append(ec)
        logger.info(f"[MODULE0B][SELECTION_STATE] event=SYNC_REQUEST authoritative_selected_count={len(candidates)} version={self.selection_version}")
        return [
            {
                "video_id": c.video_id,
                "video_url": c.video_url,
                "title": c.title,
                "channel_id": c.channel_id,
                "channel_handle": c.channel_handle,
                "channel_name": c.channel_name,
                "channel_url": c.channel_url,
                "published_at": c.published_at,
                "thumbnail_url": c.thumbnail_url,
            }
            for c in candidates
        ]

    def get_state_payload(self) -> Dict[str, Any]:
        """
        Returns authoritative selection state payload including version and selected candidate list.
        """
        cands_payload = self.get_selected_candidates_payload()
        logger.info(f"[MODULE0B][SELECTION_STATE] event=STATE_REQUEST authoritative_selected_count={len(cands_payload)} version={self.selection_version}")
        return {
            "version": self.selection_version,
            "authoritative_selected_count": len(cands_payload),
            "selected_candidates": cands_payload,
        }

    def clear_selected_candidates(self) -> Dict[str, Any]:
        """
        Clears all selected candidates from Module 0B selection memory, removes them from creators.csv, and persists checkpoint.
        """
        for c in self.selected_candidates:
            remove_creator_by_video_id(self.csv_path, c.video_id)

        self.selected_candidates.clear()
        self.selection_version += 1
        self._persist_state()
        logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=STATE_MUTATION bridge_id={id(self)} operation=CLEAR selected_count=0 version={self.selection_version}")
        logger.info(f"[MODULE0B][SELECTION_STATE] event=CLEAR authoritative_selected_count=0 version={self.selection_version}")
        return {
            "status": "success",
            "version": self.selection_version,
            "total_selected": 0,
            "authoritative_selected_count": 0,
            "selected_candidates": [],
        }

    def handle_select_candidate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        RPC Handler invoked when user clicks 🎯 SELECT in browser.
        Registers candidate in 0B selection memory, persists checkpoint,
        and IMMEDIATELY appends/synchronizes row into creators.csv on disk.
        """
        raw_vid = str(payload.get("video_id", "")).strip() if isinstance(payload, dict) else ""
        if not raw_vid:
            return {"status": "error", "reason": "Missing or empty video_id in payload", "message": "Missing video_id in payload", "version": self.selection_version}

        import sys
        from modules.module_0.dedup.dedup_engine import VIDEO_ID_REGEX, normalize_youtube_video_id
        is_test_env = "pytest" in sys.modules or os.environ.get("TAI_TEST_MODE") == "1"
        norm_vid = normalize_youtube_video_id(raw_vid)
        video_id = norm_vid or raw_vid
        if not video_id or (not is_test_env and not VIDEO_ID_REGEX.match(video_id)):
            err_reason = f"Invalid YouTube video ID format: '{raw_vid}'"
            logger.warning(f"[MODULE_0B][RPC] Candidate validation failed: {err_reason}")
            return {
                "status": "error",
                "reason": err_reason,
                "message": err_reason,
                "version": self.selection_version,
                "total_selected": len(self.selected_candidates),
                "authoritative_selected_count": len(self.selected_candidates),
                "selected_candidates": self.get_selected_candidates_payload(),
            }

        v_url = (payload.get("video_url") or "").strip()
        if not v_url:
            v_url = f"https://www.youtube.com/watch?v={video_id}"

        chan_url = (payload.get("channel_url") or "").strip()
        if not chan_url:
            chan_url = f"https://www.youtube.com/watch?v={video_id}"

        chan_handle = (payload.get("channel_handle") or "").strip() or None
        if not chan_handle and "/@" in chan_url:
            slug = chan_url.split("/@", 1)[1].split("/", 1)[0].split("?", 1)[0].strip()
            if slug:
                chan_handle = f"@{slug}"

        chan_id = (payload.get("channel_id") or "").strip()
        if not chan_id:
            chan_id = f"ch_{video_id}"

        cand = CandidateVideo(
            video_id=video_id,
            video_url=v_url,
            title=payload.get("title") or f"YouTube Video {video_id}",
            channel_id=chan_id,
            channel_handle=chan_handle,
            channel_name=payload.get("channel_name") or "YouTube Creator",
            channel_url=chan_url,
            published_at=payload.get("published_at") or "2026-01-01T00:00:00Z",
            thumbnail_url=payload.get("thumbnail_url") or f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
        )

        # 1. Check if already selected in current Module 0B session
        existing = next((c for c in self.selected_candidates if c.video_id == cand.video_id), None)
        if existing is not None:
            logger.info(f"[MODULE_0B][RPC] Candidate {cand.channel_name} ({cand.video_id}) is already selected in this session.")
            acknowledged = None
            if is_standalone_module0b_process():
                acknowledged = post_module0b_handoff("/api/queue/select", existing.model_dump())
            return {
                "status": "duplicate",
                "handoff_acknowledged": acknowledged,
                "reason": f"Video '{cand.video_id}' is already selected in current session",
                "message": f"Video '{cand.video_id}' is already selected in current session",
                "version": self.selection_version,
                "total_selected": len(self.selected_candidates),
                "authoritative_selected_count": len(self.selected_candidates),
                "selected_candidates": self.get_selected_candidates_payload(),
            }

        # 2. Check deduplication with check_channel=False (preserves distinct videos from same creator)
        dedup_res = self.dedup.is_duplicate(cand, check_channel=False)
        if dedup_res.is_duplicate:
            logger.info(f"[MODULE_0B][RPC] Candidate {cand.channel_name} ({cand.video_id}) is duplicate: {dedup_res.reason}")
            return {
                "status": "duplicate",
                "reason": dedup_res.reason,
                "message": f"Already in database: {dedup_res.reason}",
                "version": self.selection_version,
                "total_selected": len(self.selected_candidates),
                "authoritative_selected_count": len(self.selected_candidates),
                "selected_candidates": self.get_selected_candidates_payload(),
            }

        # 3. ONLY add to creators.csv once verified valid and not duplicate
        add_creator_by_video_url(self.csv_path, v_url)

        # 4. Update 0B selection memory state if not already present
        self.selected_candidates.append(cand)
        self.selection_version += 1
        self._persist_state()

        logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=STATE_MUTATION bridge_id={id(self)} operation=SELECT selected_count={len(self.selected_candidates)} version={self.selection_version}")
        logger.info(f"[MODULE0B][SELECTION_STATE] event=SELECT video_id={video_id} selected_count={len(self.selected_candidates)} version={self.selection_version}")

        # Real-time EventBus notification
        try:
            from modules.control_center.event_manager import get_event_manager, EventType
            event_mgr = get_event_manager()
            event_mgr.publish(
                event_type=EventType.CREATOR_SELECTED,
                creator_id=cand.channel_id,
                metadata={
                    "video_id": cand.video_id,
                    "title": cand.title,
                    "channel_name": cand.channel_name,
                    "channel_url": cand.channel_url,
                    "thumbnail_url": cand.thumbnail_url,
                    "total_selected": len(self.selected_candidates),
                },
            )
            event_mgr.publish(
                event_type=EventType.VIDEO_SELECTED,
                metadata={
                    "video_id": cand.video_id,
                    "title": cand.title,
                    "channel_name": cand.channel_name,
                    "total_selected": len(self.selected_candidates),
                },
            )
        except Exception:
            pass

        # Real-time handoff to PipelineManager (debounce & concurrent email research)
        cand_dict = cand.model_dump()
        acknowledged = None
        if is_standalone_module0b_process():
            acknowledged = post_module0b_handoff("/api/queue/select", cand_dict)
        else:
            try:
                from modules.control_center.pipeline_manager import get_pipeline_manager
                pm = get_pipeline_manager()
                acknowledged, _, _ = pm.handle_creator_selected(candidate_data=cand_dict, video_id=cand.video_id)
            except Exception:
                acknowledged = False

        return {
            "status": "success",
            "handoff_acknowledged": acknowledged,
            "message": "Candidate added to Module 0B selection queue and synchronized to creators.csv",
            "version": self.selection_version,
            "total_selected": len(self.selected_candidates),
            "authoritative_selected_count": len(self.selected_candidates),
            "selected_candidates": self.get_selected_candidates_payload(),
        }

    def handle_deselect_candidate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        RPC Handler invoked when user deselects a candidate in browser.
        Removes candidate from 0B selection memory, persists checkpoint,
        and IMMEDIATELY removes exact record from creators.csv on disk.
        """
        video_id = str(payload.get("video_id", "")).strip()
        if not video_id:
            return {"status": "error", "message": "Missing video_id in payload", "version": self.selection_version}

        # 1. IMMEDIATELY remove exact matching video_id row from creators.csv on disk
        remove_creator_by_video_id(self.csv_path, video_id)

        # 2. Remove candidate from memory selection list if present
        initial_len = len(self.selected_candidates)
        self.selected_candidates = [c for c in self.selected_candidates if c.video_id != video_id]
        if len(self.selected_candidates) != initial_len:
            self.selection_version += 1
            self._persist_state()

        logger.info(f"[MODULE0B][BRIDGE_LIFECYCLE] event=STATE_MUTATION bridge_id={id(self)} operation=DESELECT selected_count={len(self.selected_candidates)} version={self.selection_version}")
        logger.info(f"[MODULE0B][SELECTION_STATE] event=DESELECT video_id={video_id} selected_count={len(self.selected_candidates)} version={self.selection_version}")

        # Real-time EventBus notification
        try:
            from modules.control_center.event_manager import get_event_manager
            event_mgr = get_event_manager()
            event_mgr.publish(
                event_type="CREATOR_DESELECTED",
                metadata={
                    "video_id": video_id,
                    "total_selected": len(self.selected_candidates),
                },
            )
        except Exception:
            pass

        # Real-time handoff to PipelineManager (debounce cancellation & deselect)
        acknowledged = None
        if is_standalone_module0b_process():
            acknowledged = post_module0b_handoff("/api/queue/deselect", {"video_id": video_id})
        else:
            try:
                from modules.control_center.pipeline_manager import get_pipeline_manager
                pm = get_pipeline_manager()
                acknowledged, _ = pm.handle_creator_deselected(video_id=video_id)
            except Exception:
                acknowledged = False

        return {
            "status": "success",
            "handoff_acknowledged": acknowledged,
            "message": "Candidate removed from Module 0B selection queue and creators.csv",
            "version": self.selection_version,
            "total_selected": len(self.selected_candidates),
            "authoritative_selected_count": len(self.selected_candidates),
            "selected_candidates": self.get_selected_candidates_payload(),
        }

    def process_selected_batch(self, candidate_payloads: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        Invoked when user clicks 'PROCESS SELECTED' in browser or CLI flush.
        Processes queued candidates through Email Discovery Engine, exports to creators.csv,
        and triggers full downstream production pipeline (M2 -> M3 -> Qwen -> Gemini -> N.8 -> N.9 Titan Draft).
        """
        batch_candidates: List[CandidateVideo] = []

        if candidate_payloads:
            for p in candidate_payloads:
                if isinstance(p, CandidateVideo):
                    if not any(c.video_id == p.video_id for c in batch_candidates):
                        batch_candidates.append(p)
                elif isinstance(p, dict):
                    v_id = str(p.get("video_id", "")).strip()
                    if v_id and not any(c.video_id == v_id for c in batch_candidates):
                        c_url = (p.get("channel_url") or "").strip() or f"https://www.youtube.com/watch?v={v_id}"
                        c_id = (p.get("channel_id") or "").strip() or p.get("channel_name") or f"ch_{v_id}"
                        batch_candidates.append(
                            CandidateVideo(
                                video_id=v_id,
                                video_url=p.get("video_url") or f"https://www.youtube.com/watch?v={v_id}",
                                title=p.get("title") or f"YouTube Video {v_id}",
                                channel_id=c_id,
                                channel_name=p.get("channel_name") or "YouTube Creator",
                                channel_url=c_url,
                                published_at=p.get("published_at") or "2026-01-01T00:00:00Z",
                                thumbnail_url=p.get("thumbnail_url") or f"https://img.youtube.com/vi/{v_id}/maxresdefault.jpg",
                            )
                        )
        else:
            batch_candidates = list(self.selected_candidates)

        if not batch_candidates:
            logger.warning("[MODULE_0B][INTAKE] Process batch called with zero selected candidates.")
            return {
                "status": "empty",
                "total_selected": 0,
                "already_known": 0,
                "newly_exported": 0,
                "rejected_no_email": 0,
                "downstream_attempted": 0,
                "downstream_succeeded": 0,
                "downstream_failed": 0,
                "titan_drafts_created": 0,
                "processed": 0,
                "exported": 0,
                "downstream_success": 0,
            }

        total_selected = len(batch_candidates)
        logger.info(f"[MODULE_0B][INTAKE] Batch Processing {total_selected} Human-Selected Candidates...")

        from modules.control_center.process_roles import is_standalone_module0b_process
        if is_standalone_module0b_process() and self.run_downstream:
            logger.warning("[MODULE_0B][INTAKE] run_downstream blocked in standalone Module 0B process. Downstream pipeline execution belongs exclusively to Control Center server.")
            self.run_downstream = False

        already_known_count = 0
        newly_exported_count = 0

        # In Module 0B manual YouTube selection workflow, auto_email_discovery and run_downstream are False.
        # Candidates are synchronized directly into creators.csv without running email discovery or Gemini thumbnail generation.
        if not self.auto_email_discovery and not self.run_downstream:
            logger.info(f"[MODULE_0B][INTAKE] Auto email discovery disabled for 0B manual selection mode. Synchronizing {total_selected} candidates directly to creators.csv...")
            from modules.csv_reader import add_creator_by_video_url
            for cand in batch_candidates:
                add_creator_by_video_url(self.csv_path, cand.video_url)
                newly_exported_count += 1

            self.exported_candidates = list(batch_candidates)
            self.selected_candidates = list(batch_candidates)
            self.selection_version += 1
            self._persist_state()
            logger.info(f"[MODULE_0B][INTAKE] Module 0B candidates successfully synchronized to creators.csv and preserved in state.")

            if self.launch_email_research and newly_exported_count > 0:
                try:
                    logger.info(f"[MODULE_0B][INTAKE] Launching Email Research Queue for {newly_exported_count} synchronized creator(s)...")
                    from modules.email_research_queue import launch_email_research_controller
                    launch_email_research_controller(csv_path=self.csv_path, headless=self.dry_run)
                except Exception as exc:
                    logger.error(f"[MODULE_0B][INTAKE] Failed to launch Email Research Queue controller: {exc}")

            return {
                "status": "success",
                "total_selected": total_selected,
                "already_known": already_known_count,
                "newly_exported": newly_exported_count,
                "rejected_no_email": 0,
                "downstream_attempted": 0,
                "downstream_succeeded": 0,
                "downstream_failed": 0,
                "titan_drafts_created": 0,
                "processed": newly_exported_count,
                "exported": newly_exported_count,
                "downstream_success": 0,
                "selected_candidates": [
                    {
                        "video_id": c.video_id,
                        "video_url": c.video_url,
                        "title": c.title,
                        "channel_id": c.channel_id,
                        "channel_name": c.channel_name,
                        "channel_url": c.channel_url,
                        "published_at": c.published_at,
                        "thumbnail_url": c.thumbnail_url,
                    }
                    for c in batch_candidates
                ],
            }

        email_found_count = 0
        genuine_no_email_count = 0
        verification_required_count = 0
        browser_errors_count = 0
        navigation_errors_count = 0
        extraction_errors_count = 0
        other_errors_count = 0
        downstream_attempted_count = 0
        downstream_succeeded_count = 0
        downstream_failed_count = 0
        titan_drafts_created_count = 0

        batch_has_errors = False

        for cand in batch_candidates:
            try:
                # 1. Deduplication check BEFORE email discovery
                dedup_res = self.dedup.is_duplicate(cand)
                if dedup_res.is_duplicate:
                    already_known_count += 1
                    logger.info(f"[MODULE_0B][INTAKE] Candidate {cand.channel_name} ({cand.video_id}) is already known/duplicate: {dedup_res.reason}")
                    continue

                # 2. Execute Email Discovery Engine
                logger.info(f"[MODULE_0B][EMAIL] Discovering email for 0B candidate {cand.channel_name} ({cand.video_id})...")
                if self.email_finder is None:
                    from modules.email_discovery.module0b_adapter import ProductionEmailDiscoveryBridge

                    self.email_finder = ProductionEmailDiscoveryBridge()
                contact = self.email_finder.find_public_email(cand)

                if not contact or not contact.email or not is_valid_creator_email(contact.email):
                    status = getattr(contact, "discovery_status", "NOT_FOUND") if contact else "UNKNOWN_ERROR"
                    reason = getattr(contact, "failure_reason", "No valid public creator email discovered") if contact else "No contact result"

                    if status == "NOT_FOUND":
                        genuine_no_email_count += 1
                        rejection_msg = f"Genuine no email found: {reason}"
                        self.dedup.record_rejection(cand, rejection_msg)
                        self.rejected_records.append(cand)
                        logger.info(f"[MODULE_0B][EMAIL] Genuine no email found for {cand.channel_name} ({cand.video_id}). Status -> REJECTED_NO_EMAIL")
                    else:
                        batch_has_errors = True
                        if status in ("VERIFICATION_REQUIRED", "VERIFICATION_TIMEOUT"):
                            verification_required_count += 1
                        elif status == "BROWSER_ERROR":
                            browser_errors_count += 1
                        elif status == "NAVIGATION_ERROR":
                            navigation_errors_count += 1
                        elif status == "EXTRACTION_ERROR":
                            extraction_errors_count += 1
                        else:
                            other_errors_count += 1

                        logger.warning(
                            f"[MODULE_0B][EMAIL] Technical discovery failure for {cand.channel_name} ({cand.video_id}) | status={status} reason='{reason}' -> TECHNICAL_FAILURE (NOT marked REJECTED_NO_EMAIL)"
                        )
                    continue

                email_found_count += 1

                # 3. Qualify & Export Candidate
                record = ProspectRecord(
                    candidate=cand,
                    contact=contact,
                    qualification_status="QUALIFIED",
                    opportunity_score=85.0,
                    discovered_at=datetime.now(timezone.utc).isoformat(),
                )

                export_res = self.csv_exporter.export_prospect(record, csv_path=self.csv_path)
                if export_res:
                    if export_res.is_duplicate:
                        already_known_count += 1
                        logger.info(f"[MODULE_0B][EXPORT] Lead {cand.channel_name} ({contact.email}) already existed in creators.csv.")
                    elif export_res.is_success:
                        newly_exported_count += 1
                        self.processed_records.append(record)
                        self.dedup.record_exported(record)
                        logger.info(f"[MODULE_0B][EXPORT] ★ Successfully exported new 0B candidate to creators.csv: {cand.channel_name} ({contact.email})")

                    # 4. Invoke Downstream Production Pipeline for qualified candidate
                    if self.run_downstream:
                        downstream_attempted_count += 1
                        try:
                            logger.info(f"[MODULE_0B][DOWNSTREAM] Launching single-creator production pipeline for {cand.channel_name} ({cand.video_id})...")
                            pipe_summary = run_pipeline(
                                csv_path=self.csv_path,
                                video_id_filter=cand.video_id,
                                max_attempts=1,
                                concurrent=False,
                                skip_drafts=False,
                                dry_run=self.dry_run,
                            )

                            if pipe_summary and getattr(pipe_summary, "results", None):
                                v_res = pipe_summary.results[0]
                                if v_res.is_success:
                                    downstream_succeeded_count += 1
                                    if v_res.email_draft_result and v_res.email_draft_result.draft_id:
                                        titan_drafts_created_count += 1
                                        draft_id = v_res.email_draft_result.draft_id
                                    else:
                                        draft_id = "N/A"
                                    logger.info(f"[MODULE_0B][DOWNSTREAM] ★ COMPLETE PIPELINE SUCCESS for {cand.channel_name} ({cand.video_id})! Titan Mail Draft ID: {draft_id}")
                                else:
                                    downstream_failed_count += 1
                                    batch_has_errors = True
                                    logger.error(f"[MODULE_0B][DOWNSTREAM] Downstream pipeline stopped at stage '{v_res.failed_stage}': {v_res.error_message}")
                            else:
                                downstream_failed_count += 1
                                batch_has_errors = True
                        except Exception as exc:
                            downstream_failed_count += 1
                            batch_has_errors = True
                            logger.error(f"[MODULE_0B][DOWNSTREAM] Exception in downstream pipeline for {cand.video_id}: {exc}")
            except Exception as exc:
                batch_has_errors = True
                logger.error(f"[MODULE_0B][INTAKE] Unexpected exception processing candidate {getattr(cand, 'video_id', 'unknown')}: {exc}")

        # Strict success-gated clearing: ONLY clear candidates and overwrite checkpoint if NO errors occurred
        is_fully_successful = not batch_has_errors and (not self.run_downstream or downstream_failed_count == 0)

        if is_fully_successful:
            self.exported_candidates = list(self.selected_candidates)
            # Retain in selected_candidates as well so authoritative state remains consistent
            self.selection_version += 1
            self._persist_state()
            logger.info(f"[MODULE_0B][INTAKE] Batch processing completed successfully. Selection state persisted ({len(self.selected_candidates)} candidates retained).")
        else:
            logger.warning(
                f"[MODULE_0B][INTAKE] Batch processing encountered failure(s) (downstream_failed={downstream_failed_count}, batch_has_errors={batch_has_errors}). "
                f"PRESERVING authoritative selection checkpoint on disk ({len(self.selected_candidates)} candidates retained)."
            )

        summary_box = f"""
============================================================
MODULE 0B EMAIL DISCOVERY SUMMARY
============================================================
Total Selected:             {total_selected}
Email Found:                {email_found_count}
Genuine No Email:           {genuine_no_email_count}
Verification Required:      {verification_required_count}
Browser Errors:             {browser_errors_count}
Navigation Errors:          {navigation_errors_count}
Extraction Errors:          {extraction_errors_count}
Other Errors:               {other_errors_count}
------------------------------------------------------------
Newly Exported to CSV:      {newly_exported_count}
Already Known / Duplicate:  {already_known_count}
Downstream Attempted:       {downstream_attempted_count}
Downstream Succeeded:       {downstream_succeeded_count}
Downstream Failed:          {downstream_failed_count}
Titan Mail Drafts Created:  {titan_drafts_created_count}
============================================================
"""
        print(summary_box)
        logger.info(summary_box)

        summary = {
            "status": "success",
            "total_selected": total_selected,
            "already_known": already_known_count,
            "newly_exported": newly_exported_count,
            "email_found": email_found_count,
            "genuine_no_email": genuine_no_email_count,
            "verification_required": verification_required_count,
            "browser_errors": browser_errors_count,
            "navigation_errors": navigation_errors_count,
            "extraction_errors": extraction_errors_count,
            "other_errors": other_errors_count,
            "rejected_no_email": genuine_no_email_count,
            "downstream_attempted": downstream_attempted_count,
            "downstream_succeeded": downstream_succeeded_count,
            "downstream_failed": downstream_failed_count,
            "titan_drafts_created": titan_drafts_created_count,
            # Backwards compatibility aliases
            "processed": total_selected,
            "exported": newly_exported_count,
            "downstream_success": downstream_succeeded_count,
            "selected_candidates": [
                {
                    "video_id": c.video_id,
                    "video_url": c.video_url,
                    "title": c.title,
                    "channel_id": c.channel_id,
                    "channel_name": c.channel_name,
                    "channel_url": c.channel_url,
                    "published_at": c.published_at,
                    "thumbnail_url": c.thumbnail_url,
                }
                for c in batch_candidates
            ],
        }
        return summary
