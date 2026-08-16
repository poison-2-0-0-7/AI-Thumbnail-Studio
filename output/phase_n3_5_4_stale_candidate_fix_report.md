# PHASE N.3.5.4 — STALE CANDIDATE PERSISTENCE & FRESH-RUN ISOLATION REPORT

**Project:** D:\Afsar\app development\AI Thumbnail Studio  
**Date:** 2026-08-16  
**Status:** Complete  

---

## 1. Previous Bug & Root Cause Analysis

* **Bug:** When a fresh Gemini generation run failed Canvas extraction across all attempts, the controller evaluated `rank_and_select_best_candidate()`, selected Attempt 1, found an uncleaned `attempt_001.png` file on disk from a previous run (at 14:03:21 UTC), and executed `shutil.copy2(selected_img_path, final_output_image_path)`, falsely persisting an old artifact and logging `artifact_persisted`.
* **Root Cause:**
  1. Stale `attempt_*.png` files from prior runs remained in `data/generated_thumbnails/<video_id>/`.
  2. Failed attempts did not remove residual/partial files on disk.
  3. `shutil.copy2()` was executed unconditionally whenever `selected_img_path.exists()`, regardless of whether the selected candidate passed or failed in the current run.

---

## 2. Fresh-Run Isolation & Persistence Invariants Implemented

1. **Fresh-Run Cleanup (`force_refresh=True`):** At the start of `run_controlled_generation()`, all existing `attempt_*.png` files in `data/generated_thumbnails/<video_id>/` are cleanly unlinked before attempt 1 begins.
2. **Failed Attempt Cleanup:** Inside the attempt loop, if `generate_thumbnail_via_gemini_web` returns `success is False`, any residual file at `attempt_img_path` is immediately unlinked.
3. **Strict Candidate Persistence Condition:** `shutil.copy2(selected_img_path, final_output_image_path)` is executed **ONLY** if the selected attempt record was successful in the current run (`action_taken in ("ACCEPT", "ACCEPT_REVIEW")` or `qa_status in ("PASS", "REVIEW")`).
4. **Clean Failure Path:** If all current attempts fail (`qa_status == "FAIL"`), `shutil.copy2()` is skipped, `artifact_persisted` is NOT logged, no old final thumbnail is copied or rescued, and `run_controlled_generation()` returns `final_status="FAIL"`.

---

## 3. Test Suite Verification

* **New Regression Suite (`tests/test_phase_n3_5_4_candidate_isolation.py`):** **8 PASSED / 0 FAILED** in 0.88s.
  - TEST 1: Old `attempt_001.png` exists, current run fails -> Old candidate NOT selected.
  - TEST 2: Old final generated thumbnail exists, current run fails -> No new artifact persisted, returns `FAIL`.
  - TEST 3: Current run attempt 1 succeeds -> Current attempt selected & persisted.
  - TEST 4: Current run attempts 1, 2, 3 fail -> Returns `FAIL`.
  - TEST 5: Attempt 1 fails, attempt 2 succeeds -> Attempt 2 selected & persisted.
  - TEST 6: Previous attempt directory exists, fresh `force_refresh=True` -> Stale attempt files wiped at start.
  - TEST 7: Successful current run persists final artifact correctly (`artifact_persisted`).
  - TEST 8: Retry behavior & attempt loop limits preserved.
* **Full Test Suite:** **606 PASSED / 0 FAILED** in 155.83s.

---

## 4. Files Modified & Intentionally Unchanged

* **Files Modified:**
  - [`modules/thumbnail_generation_controller.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/thumbnail_generation_controller.py)
  - [`tests/test_phase_n3_5_4_candidate_isolation.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/tests/test_phase_n3_5_4_candidate_isolation.py)
* **Files Intentionally Unchanged:**
  - [`modules/gemini_browser_automation.py`](file:///D:/Afsar/app%20development/AI%20Thumbnail%20Studio/modules/gemini_browser_automation.py) (UNCHANGED)
  - `creators.csv` (UNCHANGED)
  - Prompt modules (UNCHANGED)
  - Canvas contract (UNCHANGED)
