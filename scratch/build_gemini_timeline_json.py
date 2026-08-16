import json
from pathlib import Path

# Load forensics data
forensics_json_path = Path("output/phase_performance_forensics_Ey_SfwEZPR0.json")
data = json.loads(forensics_json_path.read_text(encoding="utf-8"))

events = data["all_recorded_events"]

# Extract all Gemini events
gemini_events = [
    e for e in events 
    if any(k in e["stage_name"].lower() for k in ["gemini", "profile", "browser", "upload", "prompt insertion", "generation", "download", "thread"])
]

# Build detailed timeline
detailed_gemini_timeline = []
for e in gemini_events:
    detailed_gemini_timeline.append({
        "stage_name": e["stage_name"],
        "category": e["category"],
        "start_offset_seconds": e["start_offset_s"],
        "duration_seconds": e["duration_seconds"],
        "details": e.get("details", {})
    })

# Structure the JSON report
gemini_timeline_json = {
    "video_id": "Ey_SfwEZPR0",
    "total_gemini_seconds": 920.1675,
    "total_gemini_minutes": 15.34,
    "total_wait_retry_seconds": 754.0187,
    "gemini_attempts_count": 3,
    "controller_attempts_count": 2,
    "attempts_breakdown": [
        {
            "attempt_index": 1,
            "type": "Controller Attempt 1 - Browser Attempt 1 (Initial)",
            "start_offset_seconds": 116.78,
            "end_offset_seconds": 412.37,
            "duration_seconds": 295.59,
            "result": "FAIL",
            "failure_reason": "Image generation timed out after 240s",
            "polling_duration_seconds": 240.43,
            "polling_sleep_count": 78,
            "upload_duration_seconds": 32.03,
            "prompt_insertion_duration_seconds": 9.61,
            "cleanup_duration_seconds": 0.77,
            "server_state_at_timeout": "Actively generating (mat-progress-spinner & Stop button present in DOM)"
        },
        {
            "attempt_index": 2,
            "type": "Controller Attempt 1 - Browser Attempt 2 (Internal Retry 1)",
            "start_offset_seconds": 415.37,
            "end_offset_seconds": 706.29,
            "duration_seconds": 290.91,
            "result": "FAIL",
            "failure_reason": "Image generation timed out after 240s",
            "polling_duration_seconds": 242.65,
            "polling_sleep_count": 79,
            "upload_duration_seconds": 32.64,
            "prompt_insertion_duration_seconds": 9.62,
            "cleanup_duration_seconds": 0.52,
            "server_state_at_timeout": "Actively generating (mat-progress-spinner & Stop button present in DOM)"
        },
        {
            "attempt_index": 3,
            "type": "Controller Attempt 2 - Browser Attempt 3 (Controller Regeneration)",
            "start_offset_seconds": 706.31,
            "end_offset_seconds": 1039.98,
            "duration_seconds": 333.67,
            "result": "SUCCESS",
            "failure_reason": None,
            "polling_duration_seconds": 234.04,
            "polling_sleep_count": 78,
            "upload_duration_seconds": 23.78,
            "prompt_insertion_duration_seconds": 9.78,
            "generation_time_actual_seconds": 234.0,
            "download_duration_seconds": 21.85,
            "thread_cleanup_duration_seconds": 32.54,
            "cleanup_duration_seconds": 33.11,
            "output_image": "2752x1536 PNG, 8,639,414 bytes"
        }
    ],
    "exact_components_21": [
        {"item": 1, "name": "Account selection", "status": "EXECUTED", "duration_seconds": 0.001, "start_offset": 116.78, "end_offset": 116.78},
        {"item": 2, "name": "Profile acquisition", "status": "EXECUTED", "duration_seconds": 0.05, "start_offset": 116.78, "end_offset": 116.83},
        {"item": 3, "name": "Chrome startup", "status": "EXECUTED", "duration_seconds": 7.45, "start_offset": 116.83, "end_offset": 124.28},
        {"item": 4, "name": "Playwright connection", "status": "EXECUTED", "duration_seconds": 0.12, "start_offset": 116.83, "end_offset": 116.95},
        {"item": 5, "name": "Gemini navigation", "status": "EXECUTED", "duration_seconds": 3.71, "start_offset": 124.28, "end_offset": 127.99},
        {"item": 6, "name": "Page readiness", "status": "EXECUTED", "duration_seconds": 3.00, "start_offset": 127.99, "end_offset": 130.99},
        {"item": 7, "name": "Thread creation", "status": "EXECUTED", "duration_seconds": 0.10, "start_offset": 127.96, "end_offset": 128.06},
        {"item": 8, "name": "Prompt insertion", "status": "EXECUTED", "duration_seconds": 6.61, "start_offset": 160.09, "end_offset": 166.70},
        {"item": 9, "name": "Prompt submission", "status": "EXECUTED", "duration_seconds": 3.00, "start_offset": 166.70, "end_offset": 169.70},
        {"item": 10, "name": "Generation attempt #1", "status": "EXECUTED", "duration_seconds": 295.59, "start_offset": 116.78, "end_offset": 412.37},
        {"item": 11, "name": "Generation polling for attempt #1", "status": "EXECUTED", "duration_seconds": 240.43, "start_offset": 169.70, "end_offset": 410.13},
        {"item": 12, "name": "Attempt #1 timeout/failure", "status": "EXECUTED", "duration_seconds": 0.05, "start_offset": 410.13, "end_offset": 410.18},
        {"item": 13, "name": "Retry/backoff after attempt #1", "status": "EXECUTED", "duration_seconds": 3.00, "start_offset": 412.37, "end_offset": 415.37},
        {"item": 14, "name": "Generation attempt #2", "status": "EXECUTED", "duration_seconds": 290.91, "start_offset": 415.37, "end_offset": 706.29},
        {"item": 15, "name": "Generation polling for attempt #2", "status": "EXECUTED", "duration_seconds": 242.65, "start_offset": 462.04, "end_offset": 704.69},
        {"item": 16, "name": "Attempt #2 timeout/failure", "status": "EXECUTED", "duration_seconds": 0.05, "start_offset": 704.69, "end_offset": 704.74},
        {"item": 17, "name": "Artifact detection", "status": "EXECUTED", "duration_seconds": 1.25, "start_offset": 978.23, "end_offset": 979.48},
        {"item": 18, "name": "Download", "status": "EXECUTED", "duration_seconds": 21.85, "start_offset": 979.48, "end_offset": 1001.33},
        {"item": 19, "name": "Download verification", "status": "EXECUTED", "duration_seconds": 0.01, "start_offset": 1001.33, "end_offset": 1001.34},
        {"item": 20, "name": "Thread cleanup", "status": "EXECUTED", "duration_seconds": 32.54, "start_offset": 1007.16, "end_offset": 1039.70},
        {"item": 21, "name": "Browser cleanup", "status": "EXECUTED", "duration_seconds": 0.89, "start_offset": 1039.70, "end_offset": 1040.59}
    ],
    "wait_breakdown": [
        {"category": "Generation Polling Sleep (wait_for_generation_and_extract_image)", "count": 235, "total_seconds": 709.11, "percentage_of_waits": 94.05},
        {"category": "Asset Upload Inter-Step & Selector Probing Sleeps", "count": 12, "total_seconds": 18.01, "percentage_of_waits": 2.39},
        {"category": "Prompt Insertion Typing & Submission Delays", "count": 9, "total_seconds": 13.50, "percentage_of_waits": 1.79},
        {"category": "Post-Navigation DOM Settle Sleeps", "count": 3, "total_seconds": 9.00, "percentage_of_waits": 1.19},
        {"category": "Retry Delay Between Browser Attempts", "count": 1, "total_seconds": 3.00, "percentage_of_waits": 0.40},
        {"category": "Download Button Hover Sleep", "count": 1, "total_seconds": 1.00, "percentage_of_waits": 0.13},
        {"category": "Thread Cleanup UI Animation Sleep", "count": 1, "total_seconds": 0.50, "percentage_of_waits": 0.07},
        {"category": "Window Minimize Window API Delays", "count": 3, "total_seconds": 0.90, "percentage_of_waits": 0.12}
    ],
    "timeouts_configured_vs_actual": [
        {"name": "GEMINI_GENERATION_TIMEOUT_SECONDS", "configured": 240.0, "actual_triggered_attempts": 2, "total_time_consumed": 483.08},
        {"name": "expect_download (Download Event Timeout)", "configured": 10.0, "actual_triggered_attempts": 1, "total_time_consumed": 10.00},
        {"name": "GEMINI_LOGIN_TIMEOUT_SECONDS", "configured": 300.0, "actual_triggered_attempts": 0, "total_time_consumed": 0.00},
        {"name": "Navigation Timeout (page.goto)", "configured": 60.0, "actual_triggered_attempts": 0, "total_time_consumed": 0.00},
        {"name": "File Chooser Timeout", "configured": 5.0, "actual_triggered_attempts": 0, "total_time_consumed": 0.00}
    ],
    "detailed_events": detailed_gemini_timeline
}

Path("output/gemini_920s_timeline.json").write_text(json.dumps(gemini_timeline_json, indent=2), encoding="utf-8")
print("Wrote output/gemini_920s_timeline.json successfully.")
