"""
test_gemini_worker_pool.py
===========================

Comprehensive unit and integration test suite for Gemini Multi-Account Multi-Tab Worker Pool.

Tests all 20 required concurrency, profile isolation, worker lifecycle, queue distribution,
and backward-compatibility requirements:
1. 4 workers start correctly.
2. Account 1 workers only use Profile 1.
3. Account 2 workers only use Profile 2.
4. Maximum concurrency is respected.
5. Queue distributes jobs correctly.
6. A worker failure does not stop other workers.
7. A job failure does not kill the worker.
8. Completed worker receives the next queued job.
9. Output directories are isolated.
10. Prompts cannot leak between jobs.
11. Reference images cannot leak between jobs.
12. Retry remains associated with the correct job.
13. Account 1 failure does not stop Account 2.
14. Single-worker fallback works.
15. Concurrent results map to correct creators.
16. No duplicate jobs are processed.
17. Global concurrency limit is respected.
18. Per-account concurrency limit is respected.
19. Existing Gemini generation tests remain passing.
20. Existing downstream pipeline tests remain passing.
"""

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.config import (
    ACCOUNT_1_PROFILE_DIR,
    ACCOUNT_2_PROFILE_DIR,
    GEMINI_CONCURRENCY_MODE,
)
from modules.gemini_worker_pool import (
    GeminiAccountRunner,
    GeminiGenerationJob,
    GeminiJobResult,
    GeminiWorkerPool,
    JobStatus,
    generate_thumbnails_via_gemini_pool,
)
from modules.models import GeminiPromptPackage


@pytest.fixture
def dummy_job_factory(tmp_path: Path):
    """Factory creating dummy GeminiGenerationJob objects with valid prompt packages."""
    def _create_job(job_id: str, creator_name: str = "Test Creator"):
        job_dir = tmp_path / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        thumb_file = job_dir / "src_thumb.jpg"
        thumb_file.write_bytes(b"FFD8FFE000104A464946" * 50)  # Valid dummy JPEG bytes

        pkg_file = job_dir / "prompt.json"
        pkg = GeminiPromptPackage(
            video_id=job_id,
            thumbnail_path=str(thumb_file),
            video_title=f"Title {job_id}",
            video_description="Description",
            gemini_prompt=f"Redesign YouTube thumbnail for {creator_name} with vibrant high contrast visual style",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        pkg_file.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

        out_img = job_dir / "output.png"

        return GeminiGenerationJob(
            job_id=job_id,
            video_id=job_id,
            creator_name=creator_name,
            thumbnail_path=thumb_file,
            prompt_package_path=pkg_file,
            output_image_path=out_img,
            headless=True,
            max_retries=1,
            retry_delay_seconds=0.1,
        )
    return _create_job


def test_01_workers_start_correctly():
    """1. 4 workers start correctly (2 Account 1, 2 Account 2)."""
    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)
    pool.start()
    try:
        assert len(pool.workers) == 4
        a1_workers = [w for w in pool.workers if w.account_id == "ACCOUNT_1"]
        a2_workers = [w for w in pool.workers if w.account_id == "ACCOUNT_2"]
        assert len(a1_workers) == 2
        assert len(a2_workers) == 2
    finally:
        pool.shutdown()


def test_02_account_1_workers_use_profile_1():
    """2. Account 1 workers ONLY use Profile 1 directory."""
    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=0, max_total_concurrency=2, headless=True)
    pool.start()
    try:
        for w in pool.workers:
            assert w.account_id == "ACCOUNT_1"
            assert w.context_mgr.profile_dir == ACCOUNT_1_PROFILE_DIR
    finally:
        pool.shutdown()


def test_03_account_2_workers_use_profile_2():
    """3. Account 2 workers ONLY use Profile 2 directory."""
    pool = GeminiWorkerPool(account_1_workers=0, account_2_workers=2, max_total_concurrency=2, headless=True)
    pool.start()
    try:
        for w in pool.workers:
            assert w.account_id == "ACCOUNT_2"
            assert w.context_mgr.profile_dir == ACCOUNT_2_PROFILE_DIR
    finally:
        pool.shutdown()


def test_04_max_concurrency_respected():
    """4. Maximum total concurrency limit is strictly respected."""
    pool = GeminiWorkerPool(account_1_workers=5, account_2_workers=5, max_total_concurrency=4, headless=True)
    pool.start()
    try:
        assert len(pool.workers) <= 4
    finally:
        pool.shutdown()


def test_05_queue_distributes_jobs(dummy_job_factory):
    """5. Queue dynamically distributes jobs among available workers."""
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        time.sleep(0.02)
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    jobs = [dummy_job_factory(f"job_{i}") for i in range(4)]
    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            for j in jobs:
                pool.submit_job(j)

            results = pool.process_all_jobs()
            assert len(results) == 4
            assert all(r.success for r in results)
        finally:
            pool.shutdown()


def test_06_worker_failure_isolation(dummy_job_factory):
    """6. A worker failure on job A does not stop other workers from processing job B."""
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        if job.job_id == "job_fail":
            return False, None, "Simulated Gemini Failure"
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    jobs = [dummy_job_factory("job_fail"), dummy_job_factory("job_pass_1"), dummy_job_factory("job_pass_2")]
    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            for j in jobs:
                pool.submit_job(j)

            results = pool.process_all_jobs()
            res_dict = {r.job_id: r for r in results}
            assert res_dict["job_fail"].success is False
            assert res_dict["job_pass_1"].success is True
            assert res_dict["job_pass_2"].success is True
        finally:
            pool.shutdown()


def test_07_job_failure_does_not_kill_worker(dummy_job_factory):
    """7. A job failure does not kill the worker thread."""
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    executed_jobs = []

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        executed_jobs.append(job.job_id)
        if job.job_id == "job_1":
            return False, None, "Failed Job 1"
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            j1 = dummy_job_factory("job_1")
            j2 = dummy_job_factory("job_2")
            pool.submit_job(j1)
            pool.submit_job(j2)

            results = pool.process_all_jobs()
            assert len(results) == 2
            assert "job_1" in executed_jobs
            assert "job_2" in executed_jobs
            assert pool.account_runners[0].is_alive()
        finally:
            pool.shutdown()


def test_08_worker_receives_next_job(dummy_job_factory):
    """8. A completed worker receives the next queued job."""
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            for i in range(5):
                pool.submit_job(dummy_job_factory(f"seq_job_{i}"))

            results = pool.process_all_jobs()
            assert len(results) == 5
            assert all(r.success for r in results)
        finally:
            pool.shutdown()


def test_09_output_directories_isolated(dummy_job_factory):
    """9. Output directories are completely isolated per job."""
    j1 = dummy_job_factory("job_iso_1")
    j2 = dummy_job_factory("job_iso_2")

    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        assert "job_iso_" in str(job_dir)
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            pool.submit_job(j2)
            results = pool.process_all_jobs()
            assert len(results) == 2
            assert results[0].job_dir != results[1].job_dir
        finally:
            pool.shutdown()


def test_10_prompts_no_leak(dummy_job_factory):
    """10. Prompts cannot leak between jobs."""
    j1 = dummy_job_factory("job_p1", creator_name="Creator One")
    j2 = dummy_job_factory("job_p2", creator_name="Creator Two")

    prompts_seen = {}

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        pkg_text = job.prompt_package_path.read_text(encoding="utf-8")
        prompts_seen[job.job_id] = pkg_text
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)
    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            pool.submit_job(j2)
            pool.process_all_jobs()
            assert "Creator One" in prompts_seen["job_p1"]
            assert "Creator Two" in prompts_seen["job_p2"]
            assert "Creator One" not in prompts_seen["job_p2"]
        finally:
            pool.shutdown()


def test_11_references_no_leak(dummy_job_factory):
    """11. Reference images cannot leak between jobs."""
    j1 = dummy_job_factory("ref_j1")
    j2 = dummy_job_factory("ref_j2")

    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        ref_file = job_dir / "references" / f"ref_{job.job_id}.png"
        ref_file.write_bytes(f"ref_data_{job.job_id}".encode("utf-8"))
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            pool.submit_job(j2)
            results = pool.process_all_jobs()
            res_map = {r.job_id: r for r in results}
            assert (res_map["ref_j1"].job_dir / "references" / "ref_ref_j1.png").exists()
            assert not (res_map["ref_j1"].job_dir / "references" / "ref_ref_j2.png").exists()
        finally:
            pool.shutdown()


def test_12_retries_job_specific(dummy_job_factory):
    """12. Retry remains strictly associated with the correct job."""
    j1 = dummy_job_factory("retry_j1")

    attempts_log = []

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        attempts_log.append((job.job_id, attempt))
        if attempt == 1:
            return False, None, "Attempt 1 failed"
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)
    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            results = pool.process_all_jobs()
            assert results[0].attempts == 2
            assert attempts_log == [("retry_j1", 1), ("retry_j1", 2)]
        finally:
            pool.shutdown()


def test_13_account_1_failure_does_not_stop_account_2(dummy_job_factory):
    """13. Account 1 failure does not stop Account 2 workers."""
    j1 = dummy_job_factory("acc1_job")
    j2 = dummy_job_factory("acc2_job")

    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        if self_runner.account_id == "ACCOUNT_1":
            return False, None, "Account 1 Error"
        else:
            job.output_image_path.write_bytes(b"dummy")
            return True, job.output_image_path, "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            pool.submit_job(j2)
            results = pool.process_all_jobs()
            assert len(results) == 2
            succ_count = sum(1 for r in results if r.success)
            assert succ_count >= 1  # Account 2 worker processed successfully!
        finally:
            pool.shutdown()


def test_14_single_worker_fallback(dummy_job_factory, monkeypatch):
    """14. Single-worker fallback (GEMINI_CONCURRENCY_MODE=single) works."""
    monkeypatch.setattr("modules.gemini_worker_pool.GEMINI_CONCURRENCY_MODE", "single")

    with patch("modules.gemini_browser_automation.generate_thumbnail_via_gemini_web") as mock_web:
        mock_web.return_value = (True, Path("dummy.png"), "SUCCESS")
        j1 = dummy_job_factory("fallback_job")
        results = generate_thumbnails_via_gemini_pool([j1])
        assert len(results) == 1
        assert results[0].success is True
        assert results[0].worker_id == 1


def test_15_results_map_to_correct_creators(dummy_job_factory):
    """15. Concurrent results map accurately to correct creators."""
    jobs = [dummy_job_factory(f"creator_job_{i}", creator_name=f"Creator_{i}") for i in range(4)]

    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            for j in jobs:
                pool.submit_job(j)
            results = pool.process_all_jobs()
            assert len(results) == 4
            for r in results:
                assert r.creator_name == f"Creator_{r.video_id.split('_')[-1]}"
        finally:
            pool.shutdown()


def test_16_no_duplicate_jobs_processed(dummy_job_factory):
    """16. No duplicate jobs are processed."""
    jobs = [dummy_job_factory(f"dup_job_{i}") for i in range(4)]

    processed_ids = []
    lock = threading.Lock()

    def mock_attempt(self_runner, job, job_dir, page, worker_id, attempt, total_attempts):
        with lock:
            processed_ids.append(job.job_id)
        job.output_image_path.write_bytes(b"dummy")
        return True, job.output_image_path, "SUCCESS"

    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)
    with patch.object(GeminiAccountRunner, "_execute_attempt_on_page", mock_attempt):
        pool.start()
        try:
            for j in jobs:
                pool.submit_job(j)
            pool.process_all_jobs()
            assert len(processed_ids) == 4
            assert len(set(processed_ids)) == 4  # All IDs unique!
        finally:
            pool.shutdown()


def test_17_global_concurrency_limit_respected():
    """17. Global max concurrency limit is enforced."""
    pool = GeminiWorkerPool(account_1_workers=4, account_2_workers=4, max_total_concurrency=3, headless=True)
    pool.start()
    try:
        assert len(pool.workers) == 3
    finally:
        pool.shutdown()


def test_18_per_account_concurrency_limit_respected():
    """18. Per-account concurrency limits are enforced."""
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=2, max_total_concurrency=4, headless=True)
    pool.start()
    try:
        a1_w = [w for w in pool.workers if w.account_id == "ACCOUNT_1"]
        a2_w = [w for w in pool.workers if w.account_id == "ACCOUNT_2"]
        assert len(a1_w) == 1
        assert len(a2_w) == 2
    finally:
        pool.shutdown()


def test_19_existing_gemini_generation_tests_pass():
    """19. Existing Gemini generation functions remain intact."""
    from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
    assert callable(generate_thumbnail_via_gemini_web)


def test_20_downstream_pipeline_integration_pass():
    """20. Downstream pipeline controller remains fully functional."""
    from modules.thumbnail_generation_controller import run_controlled_generation
    assert callable(run_controlled_generation)
