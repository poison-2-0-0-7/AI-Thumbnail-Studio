"""
gemini_benchmark_runner.py
==========================

Benchmark runner for evaluating Gemini Worker Pool concurrency levels (Level 1 to Level 4).

Metrics Captured per Benchmark Run:
- Level & Configuration (Workers per Account, Total Concurrency)
- Total Jobs, Successful Generations, Failed Generations, Success Rate (%)
- Total Batch Elapsed Time (s)
- Throughput (Jobs / Minute)
- Average Generation Duration (s)
- Median Generation Duration (s)
- Slowest / Fastest Generation Duration (s)
- Browser Crashes, Page Crashes, Account Errors
- Rate-Limit / Verification Challenge Indicators
- Retries Count
- System CPU (%) and RAM (MB) usage if psutil available

Generates structured JSON and Markdown reports at `output/gemini_benchmark_level_<L>_report.json` and `.md`.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from pydantic import BaseModel, Field

from modules.config import DEFAULT_GENERATED_THUMBNAIL_DIR, PROJECT_ROOT
from modules.gemini_worker_pool import (
    GeminiGenerationJob,
    GeminiJobResult,
    GeminiWorkerPool,
    JobStatus,
)

try:
    import psutil
except ImportError:
    psutil = None


class GeminiBenchmarkMetrics(BaseModel):
    level: int
    account_1_workers: int
    account_2_workers: int
    total_workers: int
    total_jobs: int
    successful_generations: int
    failed_generations: int
    success_rate_percent: float
    total_batch_time_seconds: float
    throughput_jobs_per_minute: float
    average_duration_seconds: float
    median_duration_seconds: float
    slowest_duration_seconds: float
    fastest_duration_seconds: float
    browser_crashes: int = 0
    page_crashes: int = 0
    account_errors: int = 0
    verification_challenges: int = 0
    rate_limit_events: int = 0
    total_retries: int = 0
    cpu_percent_avg: Optional[float] = None
    ram_mb_peak: Optional[float] = None
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class GeminiBenchmarkRunner:
    """Benchmark harness for evaluating Gemini Worker Pool performance across concurrency levels."""

    def __init__(self, output_dir: Optional[Path] = None) -> None:
        self.output_dir = output_dir or (PROJECT_ROOT / "output" / "benchmarks")
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def run_benchmark_level(
        self,
        level: int,
        jobs: List[GeminiGenerationJob],
        headless: bool = True,
    ) -> GeminiBenchmarkMetrics:
        """
        Execute benchmark for a specified concurrency level.
        Level 1: 1 w/account (total 2)
        Level 2: 2 w/account (total 4)
        Level 3: 3 w/account (total 6)
        Level 4: 4 w/account (total 8)
        """
        level = max(1, min(4, level))
        acc_workers = level
        total_workers = level * 2

        logger.info(
            "\n============================================================\n"
            "STARTING GEMINI WORKER POOL BENCHMARK LEVEL {lvl}\n"
            "Workers/Account: {acc_w} | Total Workers: {tot_w} | Total Jobs: {tot_j}\n"
            "============================================================",
            lvl=level,
            acc_w=acc_workers,
            tot_w=total_workers,
            tot_j=len(jobs),
        )

        cpu_samples: List[float] = []
        ram_samples: List[float] = []

        pool = GeminiWorkerPool(
            account_1_workers=acc_workers,
            account_2_workers=acc_workers,
            max_total_concurrency=total_workers,
            headless=headless,
        )

        batch_start = time.monotonic()
        try:
            pool.start()

            for j in jobs:
                pool.submit_job(j)

            # Sample system metrics while queue processes
            while not pool.job_queue.empty() or pool.metrics.get("active_workers", 0) > 0:
                if psutil:
                    try:
                        cpu_samples.append(psutil.cpu_percent(interval=None))
                        ram_samples.append(psutil.virtual_memory().used / (1024 * 1024))
                    except Exception:
                        pass
                time.sleep(0.5)

            results: List[GeminiJobResult] = pool.process_all_jobs()
        finally:
            pool.shutdown()

        batch_duration = round(time.monotonic() - batch_start, 2)

        # Calculate Benchmark Metrics
        succ_jobs = [r for r in results if r.success]
        fail_jobs = [r for r in results if not r.success]
        succ_count = len(succ_jobs)
        fail_count = len(fail_jobs)
        tot_count = len(results)

        succ_rate = round((succ_count / tot_count * 100.0) if tot_count > 0 else 0.0, 2)
        throughput = round((succ_count / batch_duration * 60.0) if batch_duration > 0 else 0.0, 2)

        durations = [r.duration_seconds for r in results if r.duration_seconds > 0]
        avg_dur = round(statistics.mean(durations), 2) if durations else 0.0
        med_dur = round(statistics.median(durations), 2) if durations else 0.0
        slowest_dur = round(max(durations), 2) if durations else 0.0
        fastest_dur = round(min(durations), 2) if durations else 0.0

        total_retries = sum(max(0, r.attempts - 1) for r in results)
        verification_events = sum(1 for r in results if "verification" in (r.status_message or "").lower())
        rate_limit_events = sum(1 for r in results if "quota" in (r.status_message or "").lower() or "limit" in (r.status_message or "").lower())
        account_errors = sum(1 for r in results if "auth" in (r.status_message or "").lower() or "account" in (r.status_message or "").lower())
        browser_crashes = sum(1 for r in results if "launch" in (r.status_message or "").lower() or "context" in (r.status_message or "").lower())

        metrics = GeminiBenchmarkMetrics(
            level=level,
            account_1_workers=acc_workers,
            account_2_workers=acc_workers,
            total_workers=total_workers,
            total_jobs=tot_count,
            successful_generations=succ_count,
            failed_generations=fail_count,
            success_rate_percent=succ_rate,
            total_batch_time_seconds=batch_duration,
            throughput_jobs_per_minute=throughput,
            average_duration_seconds=avg_dur,
            median_duration_seconds=med_dur,
            slowest_duration_seconds=slowest_dur,
            fastest_duration_seconds=fastest_dur,
            browser_crashes=browser_crashes,
            page_crashes=0,
            account_errors=account_errors,
            verification_challenges=verification_events,
            rate_limit_events=rate_limit_events,
            total_retries=total_retries,
            cpu_percent_avg=round(statistics.mean(cpu_samples), 2) if cpu_samples else None,
            ram_mb_peak=round(max(ram_samples), 2) if ram_samples else None,
        )

        self._save_reports(metrics)
        return metrics

    def _save_reports(self, metrics: GeminiBenchmarkMetrics) -> None:
        """Write JSON and Markdown benchmark reports."""
        json_path = self.output_dir / f"gemini_benchmark_level_{metrics.level}_report.json"
        md_path = self.output_dir / f"gemini_benchmark_level_{metrics.level}_report.md"

        json_path.write_text(metrics.model_dump_json(indent=2), encoding="utf-8")

        md_content = f"""# GEMINI WORKER POOL BENCHMARK REPORT — LEVEL {metrics.level}

- **Benchmark Level**: Level {metrics.level}
- **Timestamp**: `{metrics.timestamp}`
- **Account 1 Workers**: {metrics.account_1_workers}
- **Account 2 Workers**: {metrics.account_2_workers}
- **Total Concurrency**: {metrics.total_workers} workers

---

## 📊 Summary Performance Metrics

| Metric | Measured Value |
| :--- | :--- |
| **Total Jobs** | `{metrics.total_jobs}` |
| **Successful Generations** | `{metrics.successful_generations}` |
| **Failed Generations** | `{metrics.failed_generations}` |
| **Success Rate** | **`{metrics.success_rate_percent}%`** |
| **Total Batch Time** | `{metrics.total_batch_time_seconds}s` |
| **Actual Throughput** | **`{metrics.throughput_jobs_per_minute} jobs/min`** |
| **Average Job Duration** | `{metrics.average_duration_seconds}s` |
| **Median Job Duration** | `{metrics.median_duration_seconds}s` |
| **Slowest Job** | `{metrics.slowest_duration_seconds}s` |
| **Fastest Job** | `{metrics.fastest_duration_seconds}s` |

---

## 🔍 Stability & Safety Audit

| Category | Count |
| :--- | :--- |
| **Total Retries** | `{metrics.total_retries}` |
| **Browser Crashes** | `{metrics.browser_crashes}` |
| **Page Crashes** | `{metrics.page_crashes}` |
| **Account Errors** | `{metrics.account_errors}` |
| **Verification Challenges** | `{metrics.verification_challenges}` |
| **Rate-Limit / Throttling Events** | `{metrics.rate_limit_events}` |
"""
        if metrics.cpu_percent_avg is not None:
            md_content += f"\n- **Average CPU Usage**: `{metrics.cpu_percent_avg}%`\n"
        if metrics.ram_mb_peak is not None:
            md_content += f"- **Peak RAM Usage**: `{metrics.ram_mb_peak} MB`\n"

        md_path.write_text(md_content, encoding="utf-8")
        logger.info("[BENCHMARK] Saved reports to {j} and {m}", j=json_path, m=md_path)
