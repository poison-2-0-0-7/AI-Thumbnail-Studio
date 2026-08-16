import time
import json
import datetime
from pathlib import Path
from loguru import logger

from modules.pipeline import run_pipeline

VIDEO_ID = "Ey_SfwEZPR0"

logger.info("==================================================")
logger.info(f"STARTING PHASE B CONTROLLED LIVE TEST FOR {VIDEO_ID}")
logger.info("==================================================")

t_start_total = time.perf_counter()

summary = run_pipeline(
    video_id_filter=VIDEO_ID,
    force_refresh=True,
    headless=False,
)

t_end_total = time.perf_counter()
total_runtime_s = t_end_total - t_start_total

logger.info("==================================================")
logger.info(f"PHASE B LIVE TEST FINISHED IN {total_runtime_s:.2f}s ({total_runtime_s/60:.2f} min)")

if summary.results:
    v_res = summary.results[0]
    c_res = v_res.controller_result
    logger.info(f"Video ID: {v_res.video_id}")
    logger.info(f"Success: {v_res.is_success}")
    logger.info(f"Generated Thumbnail: {v_res.generated_thumbnail_path}")
    if c_res:
        logger.info(f"Total Attempts: {c_res.total_attempts}")
        logger.info(f"Final QA Score: {c_res.final_score} ({c_res.final_qa_status})")
        logger.info(f"Final Creative Score: {c_res.final_creative_score} ({c_res.final_creative_decision})")
        logger.info(f"Decision Reason: {c_res.summary_reason}")
        
    out_data = {
        "video_id": VIDEO_ID,
        "total_runtime_seconds": round(total_runtime_s, 2),
        "is_success": v_res.is_success,
        "generated_thumbnail_path": str(v_res.generated_thumbnail_path),
        "controller_result": c_res.model_dump() if c_res else None,
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    summary_p = Path("output/phase_b_live_test_summary.json")
    summary_p.write_text(json.dumps(out_data, indent=2), encoding="utf-8")
    logger.info(f"Saved summary to {summary_p}")
else:
    logger.error("No results returned by pipeline!")
