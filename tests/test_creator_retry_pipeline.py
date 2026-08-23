"""
test_creator_retry_pipeline.py
==============================

Comprehensive test suite verifying Creator-Level 3-Attempt Retry Engine.

Tests all 20 required requirements:
1. Creator succeeds on attempt 1.
2. Creator fails attempt 1 and succeeds attempt 2.
3. Creator fails attempts 1 and 2 and succeeds attempt 3.
4. Creator fails all 3 attempts -> FINAL_FAILED.
5. Attempt 4 is NEVER executed.
6. Worker 1 fails while processing Creator A -> Creator A is retried.
7. Worker 1 crashes -> other workers continue.
8. Creator A fails -> Creator B/C/D continue.
9. Retry can be executed by a different worker.
10. No creator has two simultaneous active attempts.
11. No duplicate jobs are created.
12. Attempt-specific artifacts are isolated.
13. Failed partial artifacts cannot become SUCCESS artifacts.
14. Downstream failure triggers creator retry.
15. Final failure does not abort the batch.
16. Successful creator is never retried unnecessarily.
17. Retry counter survives worker reassignment.
18. Account/profile isolation remains intact.
19. Single-worker fallback still supports 3-attempt retry behavior.
20. Final batch summary correctly reports attempts and failures.
"""

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.config import ACCOUNT_1_PROFILE_DIR, ACCOUNT_2_PROFILE_DIR
from modules.creator_retry_pipeline import (
    CreatorDownstreamJob,
    CreatorJobResult,
    CreatorJobState,
    CreatorRetryPipelineEngine,
    classify_failure_retryability,
    format_creator_downstream_summary,
)
from modules.gemini_worker_pool import (
    GeminiAccountRunner,
    GeminiWorkerPool,
    generate_thumbnails_via_creator_pool,
)
from modules.models import GeminiPromptPackage


@pytest.fixture
def dummy_creator_job_factory(tmp_path: Path):
    """Factory creating dummy CreatorDownstreamJob objects with valid prompt packages."""
    def _create_job(job_id: str, creator_name: str = "Test Creator"):
        job_dir = tmp_path / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        thumb_file = job_dir / "src_thumb.jpg"
        thumb_file.write_bytes(b"FFD8FFE000104A464946" * 50)

        pkg_file = job_dir / "prompt.json"
        pkg = GeminiPromptPackage(
            video_id=job_id,
            thumbnail_path=str(thumb_file),
            video_title=f"Title {job_id}",
            video_description="Description",
            gemini_prompt=f"Redesign YouTube thumbnail for {creator_name} with vibrant visual style",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        pkg_file.write_text(pkg.model_dump_json(indent=2), encoding="utf-8")

        out_img = job_dir / "final_output.png"

        return CreatorDownstreamJob(
            job_id=job_id,
            creator_id=f"creator_{job_id}",
            video_id=job_id,
            creator_name=creator_name,
            creator_email=f"{job_id}@example.com",
            thumbnail_path=thumb_file,
            prompt_package_path=pkg_file,
            output_image_path=out_img,
            headless=True,
            max_attempts=3,
        )
    return _create_job


def test_01_creator_succeeds_on_attempt_1(dummy_creator_job_factory):
    """1. Creator succeeds on attempt 1 -> attempts=1, status=SUCCESS."""
    job = dummy_creator_job_factory("c_succ_1")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(results) == 1
            res = results[0]
            assert res.status == CreatorJobState.SUCCESS
            assert res.attempts == 1
            assert res.failed_attempts == 0
            assert res.generated_image_path.exists()
        finally:
            pool.shutdown()


def test_02_creator_fails_attempt_1_succeeds_attempt_2(dummy_creator_job_factory):
    """2. Creator fails attempt 1 and succeeds on attempt 2 -> attempts=2, status=SUCCESS."""
    job = dummy_creator_job_factory("c_succ_2")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    attempts_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_seen.append(job.attempt_number)
        if job.attempt_number == 1:
            return False, None, "gemini_generation", "Transient Browser Error"

        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(results) == 1
            res = results[0]
            assert res.status == CreatorJobState.SUCCESS
            assert res.attempts == 2
            assert res.failed_attempts == 1
            assert attempts_seen == [1, 2]
        finally:
            pool.shutdown()


def test_03_creator_fails_attempts_1_2_succeeds_attempt_3(dummy_creator_job_factory):
    """3. Creator fails attempts 1 and 2, succeeds on attempt 3 -> attempts=3, status=SUCCESS."""
    job = dummy_creator_job_factory("c_succ_3")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    attempts_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_seen.append(job.attempt_number)
        if job.attempt_number < 3:
            return False, None, "gemini_generation", f"Transient Error Attempt {job.attempt_number}"

        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(results) == 1
            res = results[0]
            assert res.status == CreatorJobState.SUCCESS
            assert res.attempts == 3
            assert res.failed_attempts == 2
            assert attempts_seen == [1, 2, 3]
        finally:
            pool.shutdown()


def test_04_creator_fails_all_3_attempts(dummy_creator_job_factory):
    """4. Creator fails all 3 attempts -> FINAL_FAILED, skipped=True."""
    job = dummy_creator_job_factory("c_fail_all")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    attempts_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_seen.append(job.attempt_number)
        return False, None, "image_validation", f"Validation Failed Attempt {job.attempt_number}"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(results) == 1
            res = results[0]
            assert res.status == CreatorJobState.FINAL_FAILED
            assert res.attempts == 3
            assert res.skipped is True
            assert res.last_failed_stage == "image_validation"
            assert attempts_seen == [1, 2, 3]
        finally:
            pool.shutdown()


def test_05_attempt_4_is_never_executed(dummy_creator_job_factory):
    """5. Attempt 4 is NEVER executed under any circumstances."""
    job = dummy_creator_job_factory("c_no_att_4")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    attempts_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_seen.append(job.attempt_number)
        return False, None, "gemini_generation", "Persistent Error"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(results) == 1
            assert max(attempts_seen) == 3
            assert 4 not in attempts_seen
        finally:
            pool.shutdown()


def test_06_worker_1_fails_creator_a_retried(dummy_creator_job_factory):
    """6. Worker 1 fails while processing Creator A -> Creator A is retried."""
    job = dummy_creator_job_factory("c_worker_fail")
    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        if job.attempt_number == 1:
            return False, None, "worker_crash", "Worker 1 Browser Connection Lost"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(results) == 1
            assert results[0].status == CreatorJobState.SUCCESS
            assert results[0].attempts == 2
        finally:
            pool.shutdown()


def test_07_worker_crash_other_workers_continue(dummy_creator_job_factory):
    """7. Worker 1 crashes -> other workers continue processing jobs."""
    j1 = dummy_creator_job_factory("c_crash_1")
    j2 = dummy_creator_job_factory("c_crash_2")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        if self_runner.account_id == "ACCOUNT_1" and job.attempt_number == 1:
            return False, None, "account_crash", "Account 1 Context Crashed"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            pool.submit_job(j2)
            results = pool.process_all_jobs()
            assert len(results) == 2
            assert all(r.status == CreatorJobState.SUCCESS for r in results)
        finally:
            pool.shutdown()


def test_08_creator_a_fails_creators_b_c_continue(dummy_creator_job_factory):
    """8. Creator A fails -> Creators B, C, D continue normally."""
    j_fail = dummy_creator_job_factory("c_fail")
    j_b = dummy_creator_job_factory("c_b")
    j_c = dummy_creator_job_factory("c_c")

    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        if job.job_id == "c_fail":
            return False, None, "gemini_generation", "Persistent Error on Creator A"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j_fail)
            pool.submit_job(j_b)
            pool.submit_job(j_c)
            results = pool.process_all_jobs()
            res_dict = {r.job_id: r for r in results}
            assert res_dict["c_fail"].status == CreatorJobState.FINAL_FAILED
            assert res_dict["c_b"].status == CreatorJobState.SUCCESS
            assert res_dict["c_c"].status == CreatorJobState.SUCCESS
        finally:
            pool.shutdown()


def test_09_retry_executed_by_different_worker(dummy_creator_job_factory):
    """9. Retry can be executed by a different worker/account."""
    job = dummy_creator_job_factory("c_multi_worker")
    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)

    workers_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        workers_seen.append((worker_id, self_runner.account_id))
        if job.attempt_number == 1:
            return False, None, "gemini_generation", "Attempt 1 Failed"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert results[0].status == CreatorJobState.SUCCESS
            assert len(workers_seen) == 2
        finally:
            pool.shutdown()


def test_10_no_simultaneous_active_attempts(dummy_creator_job_factory):
    """10. No creator has two simultaneous active attempts running."""
    engine = CreatorRetryPipelineEngine(max_attempts_per_creator=3)
    job = dummy_creator_job_factory("c_lock_test")

    registered_1 = engine.register_attempt_start(job, worker_id=1, account_id="ACCOUNT_1")
    assert registered_1 is True

    # Attempt to register duplicate attempt before attempt 1 finishes
    registered_dup = engine.register_attempt_start(job, worker_id=2, account_id="ACCOUNT_2")
    assert registered_dup is False  # Rejected duplicate!


def test_11_no_duplicate_jobs_created(dummy_creator_job_factory):
    """11. Same job ID / creator ID is preserved across retries."""
    job = dummy_creator_job_factory("c_traced_id")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    job_ids_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        job_ids_seen.append(job.job_id)
        if job.attempt_number < 3:
            return False, None, "transient", "Fail"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert set(job_ids_seen) == {"c_traced_id"}
            assert len(job_ids_seen) == 3
            assert results[0].job_id == "c_traced_id"
        finally:
            pool.shutdown()


def test_12_attempt_specific_artifacts_isolated(dummy_creator_job_factory):
    """12. Attempt-specific temporary working directories are completely isolated."""
    job = dummy_creator_job_factory("c_dir_iso")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    dirs_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        dirs_seen.append(attempt_dir)
        if job.attempt_number == 1:
            return False, None, "stage_1", "Attempt 1 Fail"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert len(dirs_seen) == 2
            assert dirs_seen[0] != dirs_seen[1]
            assert "attempt_1" in str(dirs_seen[0])
            assert "attempt_2" in str(dirs_seen[1])
        finally:
            pool.shutdown()


def test_13_failed_artifacts_cannot_become_success_artifacts(dummy_creator_job_factory, tmp_path: Path):
    """13. Failed partial attempt artifacts are never promoted to final output."""
    job = dummy_creator_job_factory("c_atomic_promo")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        # Create partial image in attempt 1 dir but return failure
        partial = attempt_dir / "generated" / "generated_thumbnail.png"
        partial.parent.mkdir(parents=True, exist_ok=True)
        partial.write_bytes(b"CORRUPT_BYTES")
        return False, None, "downstream_validation", "Corrupt Image"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert results[0].status == CreatorJobState.FINAL_FAILED
            assert not job.output_image_path.exists()  # Atomic promotion NEVER executed!
        finally:
            pool.shutdown()


def test_14_downstream_failure_triggers_creator_retry(dummy_creator_job_factory):
    """14. Downstream processing failure triggers creator retry."""
    job = dummy_creator_job_factory("c_downstream_fail")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    attempts_log = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_log.append(job.attempt_number)
        if job.attempt_number == 1:
            return False, None, "downstream_compositing", "Before/After Compositing Failure"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert results[0].status == CreatorJobState.SUCCESS
            assert attempts_log == [1, 2]
        finally:
            pool.shutdown()


def test_15_final_failure_does_not_abort_batch(dummy_creator_job_factory):
    """15. Final failure of Creator A does not abort batch for Creator B."""
    j1 = dummy_creator_job_factory("c_batch_fail")
    j2 = dummy_creator_job_factory("c_batch_succ")

    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=1, max_total_concurrency=2, headless=True)

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        if job.job_id == "c_batch_fail":
            return False, None, "gemini_generation", "Persistent Error"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(j1)
            pool.submit_job(j2)
            results = pool.process_all_jobs()
            res_dict = {r.job_id: r for r in results}
            assert res_dict["c_batch_fail"].status == CreatorJobState.FINAL_FAILED
            assert res_dict["c_batch_succ"].status == CreatorJobState.SUCCESS
        finally:
            pool.shutdown()


def test_16_successful_creator_never_retried_unnecessarily(dummy_creator_job_factory):
    """16. Successful creator stops retrying immediately."""
    job = dummy_creator_job_factory("c_stop_succ")
    pool = GeminiWorkerPool(account_1_workers=1, account_2_workers=0, max_total_concurrency=1, headless=True)

    attempts_log = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_log.append(job.attempt_number)
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert attempts_log == [1]
            assert results[0].status == CreatorJobState.SUCCESS
        finally:
            pool.shutdown()


def test_17_retry_counter_survives_worker_reassignment(dummy_creator_job_factory):
    """17. Retry attempt_number counter survives worker/account reassignment."""
    job = dummy_creator_job_factory("c_counter_survive")
    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)

    attempts_seen = []

    def mock_attempt(self_runner, job, attempt_dir, page, worker_id):
        attempts_seen.append((job.attempt_number, worker_id, self_runner.account_id))
        if job.attempt_number < 3:
            return False, None, "gemini_generation", "Transient Error"
        gen_file = attempt_dir / "generated" / "generated_thumbnail.png"
        gen_file.parent.mkdir(parents=True, exist_ok=True)
        gen_file.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, gen_file, "complete", "SUCCESS"

    with patch.object(GeminiAccountRunner, "_execute_creator_attempt_on_page", mock_attempt):
        pool.start()
        try:
            pool.submit_job(job)
            results = pool.process_all_jobs()
            assert results[0].status == CreatorJobState.SUCCESS
            assert len(attempts_seen) == 3
            assert [a[0] for a in attempts_seen] == [1, 2, 3]
        finally:
            pool.shutdown()


def test_18_account_profile_isolation_intact():
    """18. Account 1 uses Profile 1 strictly, Account 2 uses Profile 2 strictly."""
    pool = GeminiWorkerPool(account_1_workers=2, account_2_workers=2, max_total_concurrency=4, headless=True)
    pool.start()
    try:
        a1_runners = [r for r in pool.account_runners if r.account_id == "ACCOUNT_1"]
        a2_runners = [r for r in pool.account_runners if r.account_id == "ACCOUNT_2"]
        assert all(r.profile_dir == ACCOUNT_1_PROFILE_DIR for r in a1_runners)
        assert all(r.profile_dir == ACCOUNT_2_PROFILE_DIR for r in a2_runners)
    finally:
        pool.shutdown()


def test_19_single_worker_fallback_supports_3_attempt_retry(dummy_creator_job_factory, monkeypatch):
    """19. Single-worker fallback mode (GEMINI_CONCURRENCY_MODE=single) supports 3-attempt retry."""
    monkeypatch.setattr("modules.gemini_worker_pool.GEMINI_CONCURRENCY_MODE", "single")

    attempts_log = []

    def mock_web(*args, **kwargs):
        att = len(attempts_log) + 1
        attempts_log.append(att)
        if att < 2:
            return False, None, "Transient Web Failure"
        out_path = kwargs.get("output_image_path")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"FFD8FFE000104A464946" * 20)
        return True, out_path, "SUCCESS"

    with patch("modules.gemini_browser_automation.generate_thumbnail_via_gemini_web", side_effect=mock_web):
        j1 = dummy_creator_job_factory("c_fallback_retry")
        results = generate_thumbnails_via_creator_pool([j1])
        assert len(results) == 1
        assert results[0].status == CreatorJobState.SUCCESS
        assert results[0].attempts == 2
        assert attempts_log == [1, 2]


def test_20_final_batch_summary_format(dummy_creator_job_factory):
    """20. Final batch summary report correctly reports attempts and failures."""
    r1 = CreatorJobResult(
        job_id="j1",
        creator_id="c1",
        video_id="vid1",
        creator_name="Creator A",
        creator_email="a@example.com",
        status=CreatorJobState.SUCCESS,
        success=True,
        attempts=1,
        failed_attempts=0,
        worker_id=1,
        account_id="ACCOUNT_1",
    )
    r2 = CreatorJobResult(
        job_id="j2",
        creator_id="c2",
        video_id="vid2",
        creator_name="Creator B",
        creator_email="b@example.com",
        status=CreatorJobState.FINAL_FAILED,
        success=False,
        attempts=3,
        failed_attempts=3,
        last_failed_stage="gemini_generation",
        final_error="Generation timeout after 3 attempts",
        skipped=True,
    )

    summary_text = format_creator_downstream_summary([r1, r2])
    assert "CREATOR DOWNSTREAM EXECUTION SUMMARY" in summary_text
    assert "Total Creators:           2" in summary_text
    assert "Successful:               1" in summary_text
    assert "Final Failed:             1" in summary_text
    assert "Creator A (vid1)" in summary_text
    assert "SUCCESS" in summary_text
    assert "1 attempt(s)" in summary_text
    assert "Creator B (vid2)" in summary_text
    assert "FINAL_FAILED" in summary_text
    assert "3 attempt(s)" in summary_text
