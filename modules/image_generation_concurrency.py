"""
image_generation_concurrency.py
===============================

Bounded 8-Concurrent Image Generation Worker Pool & Concurrency Watermark Tracker.

Key Architecture & Guarantees:
1. Strict 8-Way Concurrency Boundary: MAX_CONCURRENT_IMAGE_GENERATIONS = 8.
2. Independent Execution: Up to 8 image-generation jobs can be ACTIVE simultaneously.
3. Queueing & Backpressure: 9th+ jobs wait in queue until an active worker slot completes.
4. Concurrency Watermark: Tracks real-time active jobs and peak watermark (max_active_generations).
5. Timestamp & Overlap Auditing: Records high-resolution start/end timestamps and proves overlapping intervals.
6. Structured Observability: Standardized [TAI][IMAGE_GEN] lifecycle logging.
7. Complete State & Retry Isolation: No global generation lock, independent per-thumbnail context.
"""

from __future__ import annotations

import datetime
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from loguru import logger


#: Maximum simultaneous image-generation jobs allowed (4 accounts × 1 worker each).
MAX_CONCURRENT_IMAGE_GENERATIONS: int = int(os.getenv("MAX_CONCURRENT_IMAGE_GENERATIONS", "4"))


@dataclass
class GenerationInterval:
    """Forensic timing record for a single image-generation job."""
    thumbnail_id: str
    worker_id: str
    slot: int
    start_time: float
    start_iso: str
    end_time: Optional[float] = None
    end_iso: Optional[str] = None
    elapsed_seconds: Optional[float] = None
    success: Optional[bool] = None
    error_reason: Optional[str] = None


class GenerationConcurrencyTracker:
    """
    Thread-safe tracker managing active generations count, peak watermark,
    queued tasks, and per-thumbnail interval overlaps.
    """

    def __init__(self, max_capacity: int = MAX_CONCURRENT_IMAGE_GENERATIONS) -> None:
        self._lock = threading.Lock()
        self.max_capacity = max_capacity
        self.active_generations: int = 0
        self.max_active_generations: int = 0
        self.queued_generations: int = 0
        self.completed_generations: int = 0
        self.failed_generations: int = 0
        self.intervals: Dict[str, GenerationInterval] = {}

    def reset(self) -> None:
        """Reset all counters and recorded intervals."""
        with self._lock:
            self.active_generations = 0
            self.max_active_generations = 0
            self.queued_generations = 0
            self.completed_generations = 0
            self.failed_generations = 0
            self.intervals.clear()

    def record_queued(self, thumbnail_id: str) -> None:
        """Record that a generation job has entered the queue."""
        with self._lock:
            self.queued_generations += 1
            logger.info(
                "\n[TAI][IMAGE_GEN][QUEUED]\nthumbnail={thumb}",
                thumb=thumbnail_id,
            )
            self._log_concurrency_unlocked()

    def record_start(self, thumbnail_id: str, worker_id: str = "worker_1", slot: int = 1) -> GenerationInterval:
        """
        Record that a generation job has become active.
        Increments active counter, decrements queued counter, updates watermark.
        Idempotent: will not double-count if called from both pool and controller.
        """
        now_perf = time.perf_counter()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with self._lock:
            if thumbnail_id in self.intervals and self.intervals[thumbnail_id].end_time is None:
                # Already active; update worker/slot if needed
                inv = self.intervals[thumbnail_id]
                if worker_id != "worker_1":
                    inv.worker_id = worker_id
                inv.slot = slot
                return inv

            self.active_generations += 1
            if self.queued_generations > 0:
                self.queued_generations -= 1
            if self.active_generations > self.max_active_generations:
                self.max_active_generations = self.active_generations

            interval = GenerationInterval(
                thumbnail_id=thumbnail_id,
                worker_id=worker_id,
                slot=slot,
                start_time=now_perf,
                start_iso=now_iso,
            )
            self.intervals[thumbnail_id] = interval

            logger.info(
                "\n[TAI][IMAGE_GEN][START]\nthumbnail={thumb}\nworker={worker}\nslot={slot}\n"
                "\n[TAI][IMAGE_GEN][ACTIVE]\nthumbnail={thumb}\nworker={worker}",
                thumb=thumbnail_id,
                worker=worker_id,
                slot=slot,
            )
            self._log_concurrency_unlocked()
            return interval

    def record_complete(self, thumbnail_id: str, worker_id: str = "worker_1", elapsed: Optional[float] = None) -> None:
        """Record that a generation job has completed successfully (idempotent)."""
        now_perf = time.perf_counter()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with self._lock:
            inv = self.intervals.get(thumbnail_id)
            if inv and inv.end_time is not None:
                # Already completed
                return

            self.active_generations = max(0, self.active_generations - 1)
            self.completed_generations += 1

            if inv:
                inv.end_time = now_perf
                inv.end_iso = now_iso
                inv.elapsed_seconds = round(now_perf - inv.start_time, 4) if elapsed is None else round(elapsed, 4)
                inv.success = True
                calc_elapsed = inv.elapsed_seconds
                eff_worker = inv.worker_id if inv.worker_id != "worker_1" else worker_id
            else:
                calc_elapsed = round(elapsed, 4) if elapsed is not None else 0.0
                eff_worker = worker_id

            logger.info(
                "\n[TAI][IMAGE_GEN][COMPLETE]\nthumbnail={thumb}\nworker={worker}\nelapsed={elapsed:.2f}s",
                thumb=thumbnail_id,
                worker=eff_worker,
                elapsed=calc_elapsed,
            )
            self._log_concurrency_unlocked()

    def record_failed(self, thumbnail_id: str, worker_id: str = "worker_1", reason: str = "unknown_error") -> None:
        """Record that a generation job has failed (idempotent)."""
        now_perf = time.perf_counter()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        # Sanitize reason string
        safe_reason = reason.replace("\n", " ").strip()
        if len(safe_reason) > 200:
            safe_reason = safe_reason[:197] + "..."

        with self._lock:
            inv = self.intervals.get(thumbnail_id)
            if inv and inv.end_time is not None:
                # Already finalized
                return

            self.active_generations = max(0, self.active_generations - 1)
            self.failed_generations += 1

            if inv:
                inv.end_time = now_perf
                inv.end_iso = now_iso
                inv.elapsed_seconds = round(now_perf - inv.start_time, 4)
                inv.success = False
                inv.error_reason = safe_reason
                eff_worker = inv.worker_id if inv.worker_id != "worker_1" else worker_id
            else:
                eff_worker = worker_id

            logger.warning(
                "\n[TAI][IMAGE_GEN][FAILED]\nthumbnail={thumb}\nworker={worker}\nreason={reason}",
                thumb=thumbnail_id,
                worker=eff_worker,
                reason=safe_reason,
            )
            self._log_concurrency_unlocked()

    def _log_concurrency_unlocked(self) -> None:
        logger.info(
            "\n[TAI][IMAGE_GEN][CONCURRENCY]\nactive={act}\nqueued={q}\ncompleted={c}\nfailed={f}\nmax={m}",
            act=self.active_generations,
            q=self.queued_generations,
            c=self.completed_generations,
            f=self.failed_generations,
            m=self.max_capacity,
        )

    def get_stats(self) -> Dict[str, Any]:
        """Return snapshot of current concurrency and watermark statistics."""
        with self._lock:
            return {
                "active_generations": self.active_generations,
                "max_active_generations": self.max_active_generations,
                "queued_generations": self.queued_generations,
                "completed_generations": self.completed_generations,
                "failed_generations": self.failed_generations,
                "max_capacity": self.max_capacity,
                "total_recorded_jobs": len(self.intervals),
            }

    def compute_overlap_proof(self) -> Dict[str, Any]:
        """
        Analyze all recorded generation intervals and calculate:
        - Max concurrent overlapping intervals (true mathematical overlap)
        - Pairwise overlap verification
        - Individual job start/end timeline
        """
        with self._lock:
            items = list(self.intervals.values())

        if not items:
            return {
                "max_simultaneous_overlap": 0,
                "total_jobs": 0,
                "intervals": [],
                "proven_concurrency_level": 0,
            }

        # Build timeline events: (timestamp, event_type, thumbnail_id)
        # start = +1, end = -1
        events: List[Tuple[float, int, str]] = []
        job_timelines = []

        for inv in items:
            s = inv.start_time
            e = inv.end_time if inv.end_time is not None else (s + (inv.elapsed_seconds or 0.001))
            events.append((s, 1, inv.thumbnail_id))
            events.append((e, -1, inv.thumbnail_id))
            job_timelines.append({
                "thumbnail_id": inv.thumbnail_id,
                "worker_id": inv.worker_id,
                "slot": inv.slot,
                "start_iso": inv.start_iso,
                "end_iso": inv.end_iso or "IN_PROGRESS",
                "start_perf": inv.start_time,
                "end_perf": inv.end_time,
                "elapsed_seconds": inv.elapsed_seconds,
                "success": inv.success,
            })

        # Sort events: if same timestamp, start (+1) comes before end (-1)
        events.sort(key=lambda x: (x[0], -x[1]))

        current_active = 0
        peak_overlap = 0
        for _, delta, _ in events:
            current_active += delta
            if current_active > peak_overlap:
                peak_overlap = current_active

        return {
            "max_simultaneous_overlap": peak_overlap,
            "max_active_watermark": self.max_active_generations,
            "total_jobs": len(items),
            "job_timelines": job_timelines,
            "concurrency_target_met": peak_overlap >= min(len(items), self.max_capacity),
        }


# Global singleton tracker
_GLOBAL_CONCURRENCY_TRACKER: Optional[GenerationConcurrencyTracker] = None
_TRACKER_LOCK = threading.Lock()


def get_generation_concurrency_tracker(max_capacity: int = MAX_CONCURRENT_IMAGE_GENERATIONS) -> GenerationConcurrencyTracker:
    """Retrieve or initialize the global GenerationConcurrencyTracker singleton."""
    global _GLOBAL_CONCURRENCY_TRACKER
    with _TRACKER_LOCK:
        if _GLOBAL_CONCURRENCY_TRACKER is None:
            _GLOBAL_CONCURRENCY_TRACKER = GenerationConcurrencyTracker(max_capacity=max_capacity)
        return _GLOBAL_CONCURRENCY_TRACKER


def reset_generation_concurrency_tracker() -> GenerationConcurrencyTracker:
    """Reset and return the global GenerationConcurrencyTracker."""
    global _GLOBAL_CONCURRENCY_TRACKER
    with _TRACKER_LOCK:
        if _GLOBAL_CONCURRENCY_TRACKER is None:
            _GLOBAL_CONCURRENCY_TRACKER = GenerationConcurrencyTracker()
        else:
            _GLOBAL_CONCURRENCY_TRACKER.reset()
        return _GLOBAL_CONCURRENCY_TRACKER


class BoundedImageGenerationPool:
    """
    Dedicated bounded image-generation worker pool executing up to
    MAX_CONCURRENT_IMAGE_GENERATIONS (8) simultaneous jobs.
    Excess jobs are queued and run as active slots complete.
    """

    def __init__(
        self,
        max_workers: int = MAX_CONCURRENT_IMAGE_GENERATIONS,
        tracker: Optional[GenerationConcurrencyTracker] = None,
    ) -> None:
        self.max_workers = max_workers
        self.tracker = tracker or get_generation_concurrency_tracker(max_capacity=max_workers)
        self.executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="ImageGenPool")
        self._shutdown = False
        self._lock = threading.Lock()

    def submit_generation_job(
        self,
        thumbnail_id: str,
        generation_fn: Callable[[], Any],
        worker_id: Optional[str] = None,
        slot: int = 1,
    ) -> Future:
        """
        Submit a thumbnail generation task to the bounded pool.
        Emits queued and start lifecycle telemetry and tracks concurrency.
        """
        if self._shutdown:
            raise RuntimeError("BoundedImageGenerationPool is shutdown.")

        eff_worker = worker_id or f"worker_{slot}"
        self.tracker.record_queued(thumbnail_id)

        def _wrapped_task() -> Any:
            self.tracker.record_start(thumbnail_id, worker_id=eff_worker, slot=slot)
            t_start = time.perf_counter()
            try:
                result = generation_fn()
                elapsed = time.perf_counter() - t_start
                self.tracker.record_complete(thumbnail_id, worker_id=eff_worker, elapsed=elapsed)
                return result
            except Exception as exc:
                elapsed = time.perf_counter() - t_start
                self.tracker.record_failed(thumbnail_id, worker_id=eff_worker, reason=str(exc))
                raise

        return self.executor.submit(_wrapped_task)

    def shutdown(self, wait: bool = True) -> None:
        """Shutdown the pool."""
        with self._lock:
            self._shutdown = True
        self.executor.shutdown(wait=wait)
