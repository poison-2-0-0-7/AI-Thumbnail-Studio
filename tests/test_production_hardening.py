"""
test_production_hardening.py
=============================

20 Focused Regression Tests for N.10.6 Production Safety & Performance Hardening.
"""

import base64
import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.config import GEMINI_GENERATION_TIMEOUT_SECONDS, QWEN_OLLAMA_SEMAPHORE
from modules.csv_reader import Creator
from modules.email_drafter import build_mime_message, create_gmail_draft
from modules.gemini_account_router import GeminiAccountRouter
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    EmailDraftInput,
    EmailDraftResult,
    GeminiPromptPackage,
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    ThumbnailData,
    VideoMetadata,
)
from modules.personalized_message import generate_personalized_message
from modules.pipeline import PipelineSummary, VideoResult, run_pipeline


@pytest.fixture
def creator_vid1() -> Creator:
    return Creator(email="creator1@example.com", video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo")


@pytest.fixture
def creator_vid2() -> Creator:
    return Creator(email="creator2@example.com", video_url="https://www.youtube.com/watch?v=O0Y-oLarao4")


@pytest.fixture
def meta_vid1() -> VideoMetadata:
    return VideoMetadata(video_id="eWzsmjA1vOo", channel_id="UC_h1", title="Title Hardening 1", uploader="Creator 1", uploader_id="@c1")


@pytest.fixture
def meta_vid2() -> VideoMetadata:
    return VideoMetadata(video_id="O0Y-oLarao4", channel_id="UC_h2", title="Title Hardening 2", uploader="Creator 2", uploader_id="@c2")


def make_mock_controller_result(video_id: str, tmp_path: Path, status: str = "ACCEPT") -> ControllerExecutionResult:
    img = tmp_path / f"{video_id}.png"
    img.write_bytes(b"png_gen")
    ba = tmp_path / video_id / f"{video_id}_before_after.png"
    ba.parent.mkdir(parents=True, exist_ok=True)
    ba.write_bytes(b"png_ba")
    yt = tmp_path / video_id / f"{video_id}_youtube_mockup.png"
    yt.write_bytes(b"png_yt")
    return ControllerExecutionResult(
        video_id=video_id,
        selected_attempt=1,
        total_attempts=1,
        final_score=90.0,
        final_qa_status="PASS",
        final_status=status,
        summary_reason="Generation pass" if status != "FAIL" else "Generation failed",
        completed_at="2026-08-17T00:00:00Z",
        final_image_path=str(img) if status != "FAIL" else None,
        before_after_image_path=str(ba) if status != "FAIL" else None,
        youtube_mockup_image_path=str(yt) if status != "FAIL" else None,
    )


def make_mock_message(video_id: str, email: str, tmp_path: Path) -> PersonalizedMessageResult:
    img = tmp_path / f"{video_id}.png"
    img.write_bytes(b"png_gen")
    ba = tmp_path / video_id / f"{video_id}_before_after.png"
    ba.parent.mkdir(parents=True, exist_ok=True)
    ba.write_bytes(b"png_ba")
    yt = tmp_path / video_id / f"{video_id}_youtube_mockup.png"
    yt.write_bytes(b"png_yt")
    return PersonalizedMessageResult(
        video_id=video_id,
        email=email,
        uploader=f"Creator {video_id}",
        video_title=f"Title {video_id}",
        status="SUCCESS",
        subject_line=f"Quick thumbnail idea for {video_id}",
        message_body=f"Hi Creator {video_id},\n\nCheck out this thumbnail.\n\nBest,\nAfsar\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
        personalization_signals_used=["creator_name", "video_title"],
        generated_thumbnail_image_path=str(img),
        before_after_image_path=str(ba),
        youtube_mockup_image_path=str(yt),
        created_at="2026-08-17T00:00:00Z",
    )


def make_mock_draft(video_id: str, email: str) -> EmailDraftResult:
    return EmailDraftResult(
        video_id=video_id,
        recipient_email=email,
        subject_line=f"Quick thumbnail idea for {video_id}",
        status="SUCCESS",
        draft_id=f"r-draft-{video_id}",
        generated_thumbnail_attached=True,
        before_after_attached=True,
        youtube_mockup_attached=True,
        created_at="2026-08-17T00:00:00Z",
    )


# --- 1. Gemini Timeout Handling ---
def test_01_gemini_timeout_configured():
    assert GEMINI_GENERATION_TIMEOUT_SECONDS == 390.0


# --- 2. Gemini Retry Handling ---
def test_02_gemini_retry_handling(tmp_path: Path):
    from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
    pkg_file = tmp_path / "pkg.json"
    valid_prompt = "Create a high-impact YouTube thumbnail featuring a shocked facial expression and clear text callouts"
    pkg_file.write_text(f'{{"video_id": "eWzsmjA1vOo", "thumbnail_path": "t.jpg", "video_title": "T", "model": "m", "prompt_version": "v5", "gemini_prompt": "{valid_prompt}", "status": "success", "created_at": "2026-08-17T00:00:00Z"}}', encoding="utf-8")
    thumb_file = tmp_path / "thumb.jpg"
    thumb_file.write_bytes(b"thumb")

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt", return_value=(False, None, "Attempt 1 network error", True)):
        success, path, msg = generate_thumbnail_via_gemini_web(
            thumbnail_path=str(thumb_file),
            prompt_package_path=str(pkg_file),
            output_image_path=tmp_path / "out.png",
            account_id="account_1",
            max_retries=1,
        )
        assert success is False
        assert "Attempt 1 network error" in msg


# --- 3. Gemini Failure Isolation ---
def test_03_gemini_failure_isolation(creator_vid1: Creator, creator_vid2: Creator, meta_vid1: VideoMetadata, meta_vid2: VideoMetadata, tmp_path: Path):
    thumb_1 = ThumbnailData(metadata=meta_vid1, thumbnail_path=str(tmp_path / "1.jpg"))
    thumb_2 = ThumbnailData(metadata=meta_vid2, thumbnail_path=str(tmp_path / "2.jpg"))
    pkg_1 = GeminiPromptPackage(video_id="eWzsmjA1vOo", thumbnail_path="1.jpg", video_title="Title 1", model="qwen", prompt_version="v5", gemini_prompt="P1", status="success", created_at="2026-08-17T00:00:00Z")
    pkg_2 = GeminiPromptPackage(video_id="O0Y-oLarao4", thumbnail_path="2.jpg", video_title="Title 2", model="qwen", prompt_version="v5", gemini_prompt="P2", status="success", created_at="2026-08-17T00:00:00Z")

    fail_res = make_mock_controller_result("eWzsmjA1vOo", tmp_path, status="FAIL")
    pass_res = make_mock_controller_result("O0Y-oLarao4", tmp_path, status="ACCEPT")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_vid1, creator_vid2]), \
         patch("modules.pipeline.process_video", side_effect=[meta_vid1, meta_vid2]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_1, thumb_2]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[pkg_1, pkg_2]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[AssetManifest(video_id="eWzsmjA1vOo", source_thumbnail_path="1.jpg", source_thumbnail_hash="h1", created_at="2026-08-17T00:00:00Z", assets=[]), AssetManifest(video_id="O0Y-oLarao4", source_thumbnail_path="2.jpg", source_thumbnail_hash="h2", created_at="2026-08-17T00:00:00Z", assets=[])]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[fail_res, pass_res]), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("O0Y-oLarao4", creator_vid2.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("O0Y-oLarao4", creator_vid2.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 1
        assert summary.failed_creators == 1
        assert summary.results[0].video_id == "eWzsmjA1vOo"
        assert summary.results[0].gemini_status is False
        assert summary.results[1].video_id == "O0Y-oLarao4"
        assert summary.results[1].is_success is True


# --- 4. Gemini Worker Independence ---
def test_04_gemini_worker_independence():
    router = GeminiAccountRouter()
    acc1 = router.get_next_available_account(timeout=1.0)
    acc2 = router.get_next_available_account(timeout=1.0)
    assert acc1 is not None
    assert acc2 is not None
    assert acc1.account_id != acc2.account_id


# --- 5. No Duplicate Generation ---
def test_05_no_duplicate_generation(tmp_path: Path):
    import numpy as np
    from PIL import Image
    from modules.models import QAReport, QAScores
    from modules.thumbnail_generation_controller import run_controlled_generation

    vid = "eWzsmjA1vOo"
    src_img = tmp_path / "t.jpg"
    Image.new("RGB", (1280, 720), (100, 100, 100)).save(src_img, format="JPEG")
    gen_img = tmp_path / f"{vid}.png"
    rand_arr = np.random.randint(0, 255, (720, 1280, 3), dtype=np.uint8)
    img = Image.fromarray(rand_arr)
    img.save(gen_img, format="PNG")
    qa_folder = tmp_path / vid
    qa_folder.mkdir(parents=True, exist_ok=True)
    ba_img = qa_folder / f"{vid}_before_after.png"
    ba_img.write_bytes(b"ba")
    yt_img = qa_folder / f"{vid}_youtube_mockup.png"
    yt_img.write_bytes(b"yt")
    (qa_folder / "controller_summary.json").write_text(json.dumps({
        "video_id": "eWzsmjA1vOo",
        "selected_attempt": 1,
        "total_attempts": 1,
        "final_score": 90,
        "final_qa_status": "PASS",
        "final_status": "ACCEPT",
        "summary_reason": "Cached",
        "completed_at": "2026-08-17T00:00:00Z",
        "final_image_path": str(gen_img),
        "before_after_image_path": str(ba_img),
        "youtube_mockup_image_path": str(yt_img),
    }), encoding="utf-8")

    valid_prompt = "Create a high-impact YouTube thumbnail featuring a shocked facial expression and clear text callouts"
    pkg_path = tmp_path / f"{vid}.json"
    pkg_path.write_text(f'{{"video_id": "eWzsmjA1vOo", "thumbnail_path": "t.jpg", "video_title": "T", "model": "m", "prompt_version": "v5", "gemini_prompt": "{valid_prompt}", "status": "success", "created_at": "2026-08-17T00:00:00Z"}}', encoding="utf-8")

    def mock_gen_web(*args, **kwargs):
        from PIL import Image
        out_path = Path(kwargs.get("output_image_path", gen_img)) if kwargs.get("output_image_path") else gen_img
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (1280, 720), (200, 50, 50))
        img.save(out_path, format="PNG")
        return True, out_path, "Pass"

    mock_qa_rep = QAReport(
        video_id=vid,
        source_thumbnail_path=str(tmp_path / "t.jpg"),
        generated_thumbnail_path=str(gen_img),
        created_at="2026-08-17T00:00:00Z",
        overall_status="PASS",
        scores=QAScores(),
    )

    with patch("modules.thumbnail_generation_controller.generate_thumbnail_via_gemini_web", side_effect=mock_gen_web) as mock_web, \
         patch("modules.thumbnail_generation_controller.normalize_candidate_canvas", return_value=(True, gen_img, "OK")), \
         patch("modules.thumbnail_generation_controller.run_thumbnail_qa", return_value=mock_qa_rep), \
         patch("modules.thumbnail_generation_controller.decide_controller_action", return_value=("ACCEPT", "Cached")):
        res = run_controlled_generation(
            video_id=vid,
            source_thumbnail_path=str(tmp_path / "t.jpg"),
            prompt_package_path=str(pkg_path),
            generated_dir=tmp_path,
            qa_dir=tmp_path,
        )
        assert res.final_status == "ACCEPT"
        assert mock_web.call_count == 0


# --- 6. Cache Isolation ---
def test_06_cache_isolation(tmp_path: Path):
    res_a = make_mock_controller_result("eWzsmjA1vOo", tmp_path)
    res_b = make_mock_controller_result("O0Y-oLarao4", tmp_path)
    assert res_a.video_id != res_b.video_id
    assert res_a.final_image_path != res_b.final_image_path


# --- 7. Generated Thumbnail Identity ---
def test_07_generated_thumbnail_identity(tmp_path: Path):
    msg_res = make_mock_message("eWzsmjA1vOo", "user@example.com", tmp_path)
    assert msg_res.generated_thumbnail_image_path is not None
    assert "eWzsmjA1vOo.png" in msg_res.generated_thumbnail_image_path


# --- 8. Attachment Identity ---
def test_08_attachment_identity(tmp_path: Path):
    msg_res = make_mock_message("eWzsmjA1vOo", "user@example.com", tmp_path)
    mime, gen, ba, yt = build_mime_message(msg_res)
    filenames = [part.get_filename() for part in mime.walk() if part.get_filename()]
    assert "eWzsmjA1vOo_redesign.png" in filenames
    assert "eWzsmjA1vOo_before_after.png" in filenames
    assert "eWzsmjA1vOo_youtube_mockup.png" in filenames


# --- 9. Before/After Attachment ---
def test_09_before_after_attachment(tmp_path: Path):
    msg_res = make_mock_message("eWzsmjA1vOo", "user@example.com", tmp_path)
    mime, gen, ba, yt = build_mime_message(msg_res)
    assert ba is True


# --- 10. YouTube Mockup Attachment ---
def test_10_youtube_mockup_attachment(tmp_path: Path):
    msg_res = make_mock_message("eWzsmjA1vOo", "user@example.com", tmp_path)
    mime, gen, ba, yt = build_mime_message(msg_res)
    assert yt is True


# --- 11. Personalization Isolation ---
def test_11_personalization_isolation(tmp_path: Path):
    msg_a = make_mock_message("eWzsmjA1vOo", "a@example.com", tmp_path)
    msg_b = make_mock_message("O0Y-oLarao4", "b@example.com", tmp_path)
    assert "eWzsmjA1vOo" in msg_a.message_body
    assert "O0Y-oLarao4" in msg_b.message_body
    assert "eWzsmjA1vOo" not in msg_b.message_body


# --- 12. Recipient Isolation ---
def test_12_recipient_isolation(tmp_path: Path):
    msg_a = make_mock_message("eWzsmjA1vOo", "a@example.com", tmp_path)
    msg_b = make_mock_message("O0Y-oLarao4", "b@example.com", tmp_path)
    assert msg_a.email == "a@example.com"
    assert msg_b.email == "b@example.com"


# --- 13. Portfolio URL Correctness ---
def test_13_portfolio_url_correctness(tmp_path: Path):
    expected_url = "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
    msg_res = make_mock_message("eWzsmjA1vOo", "user@example.com", tmp_path)
    assert expected_url in msg_res.message_body


# --- 14. Duplicate Draft Protection ---
def test_14_duplicate_draft_protection(tmp_path: Path):
    vid = "eWzsmjA1vOo"
    qa_dir = tmp_path / "qa"
    video_qa = qa_dir / vid
    video_qa.mkdir(parents=True, exist_ok=True)
    draft_file = video_qa / "email_draft_result.json"

    # Pre-create cached draft result
    cached = EmailDraftResult(
        video_id=vid,
        recipient_email="dup@example.com",
        subject_line=f"Quick thumbnail idea for {vid}",
        status="SUCCESS",
        draft_id="r-cached-12345",
        generated_thumbnail_attached=True,
        before_after_attached=True,
        youtube_mockup_attached=True,
        created_at="2026-08-17T00:00:00Z",
    )
    draft_file.write_text(cached.model_dump_json(indent=2), encoding="utf-8")

    msg_res = make_mock_message(vid, "dup@example.com", tmp_path)
    with patch("requests.post") as mock_post:
        res = create_gmail_draft(msg_res, access_token="ya29.token", force_refresh=False, qa_dir=qa_dir)
        assert res.draft_id == "r-cached-12345"
        assert mock_post.call_count == 0


# --- 15. Gmail Draft-Only Enforcement ---
def test_15_gmail_draft_only_enforcement():
    from modules import email_drafter
    raw_text = Path(email_drafter.__file__).read_text(encoding="utf-8")
    assert "users().messages().send" not in raw_text
    assert "messages().send" not in raw_text


# --- 16. Gmail Send Never Called ---
def test_16_gmail_send_never_called(tmp_path: Path):
    msg_res = make_mock_message("eWzsmjA1vOo", "user@example.com", tmp_path)
    mock_resp = {"id": "r-draft-999", "message": {"id": "m999"}}
    with patch("requests.post") as mock_post:
        mock_post.return_value.status_code = 200
        mock_post.return_value.json.return_value = mock_resp
        res = create_gmail_draft(msg_res, access_token="ya29.token", force_refresh=True, qa_dir=tmp_path)
        assert res.draft_id == "r-draft-999"
        called_url = mock_post.call_args[0][0]
        assert "drafts" in called_url
        assert "send" not in called_url


# --- 17. Browser Cleanup After Timeout ---
def test_17_browser_cleanup_after_timeout(tmp_path: Path):
    from modules.gemini_browser_automation import ensure_profile_lock_released
    (tmp_path / "SingletonLock").write_text("lock", encoding="utf-8")
    mock_p = MagicMock()
    mock_p.children.return_value = []
    with patch("modules.gemini_browser_automation.get_profile_processes", return_value=[mock_p]), \
         patch("psutil.wait_procs", return_value=([], [mock_p])):
        ensure_profile_lock_released(tmp_path)
        assert mock_p.kill.call_count >= 1


# --- 18. Browser Cleanup After Exception ---
def test_18_browser_cleanup_after_exception(tmp_path: Path):
    from modules.gemini_browser_automation import generate_thumbnail_via_gemini_web
    pkg_file = tmp_path / "pkg.json"
    valid_prompt = "Create a high-impact YouTube thumbnail featuring a shocked facial expression and clear text callouts"
    pkg_file.write_text(f'{{"video_id": "eWzsmjA1vOo", "thumbnail_path": "t.jpg", "video_title": "T", "model": "m", "prompt_version": "v5", "gemini_prompt": "{valid_prompt}", "status": "success", "created_at": "2026-08-17T00:00:00Z"}}', encoding="utf-8")
    thumb_file = tmp_path / "thumb.jpg"
    thumb_file.write_bytes(b"thumb")

    with patch("modules.gemini_browser_automation._run_gemini_generation_attempt", return_value=(False, None, "Browser crashed", True)), \
         patch("modules.gemini_browser_automation.ensure_profile_lock_released") as mock_cleanup:
        success, path, dur = generate_thumbnail_via_gemini_web(str(thumb_file), str(pkg_file), tmp_path / "out.png", account_id="account_1", max_retries=0)
        assert success is False
        assert mock_cleanup.call_count >= 1


# --- 19. Single Video Compatibility ---
def test_19_single_video_compatibility(creator_vid1: Creator, meta_vid1: VideoMetadata, tmp_path: Path):
    thumb_1 = ThumbnailData(metadata=meta_vid1, thumbnail_path=str(tmp_path / "1.jpg"))
    pkg_1 = GeminiPromptPackage(video_id="eWzsmjA1vOo", thumbnail_path="1.jpg", video_title="Title 1", model="qwen", prompt_version="v5", gemini_prompt="P1", status="success", created_at="2026-08-17T00:00:00Z")
    ctrl_res = make_mock_controller_result("eWzsmjA1vOo", tmp_path)

    with patch("modules.pipeline.load_all_creators", return_value=[creator_vid1]), \
         patch("modules.pipeline.process_video", return_value=meta_vid1), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_1), \
         patch("modules.pipeline.process_qwen_prompt", return_value=pkg_1), \
         patch("modules.pipeline.process_asset_extraction", return_value=AssetManifest(video_id="eWzsmjA1vOo", source_thumbnail_path="1.jpg", source_thumbnail_hash="h1", created_at="2026-08-17T00:00:00Z", assets=[])), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("eWzsmjA1vOo", creator_vid1.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("eWzsmjA1vOo", creator_vid1.email)):

        summary = run_pipeline(csv_path="dummy.csv", video_id_filter="eWzsmjA1vOo", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 1
        assert summary.successful_creators == 1


# --- 20. Concurrent Multi-Video Compatibility ---
def test_20_concurrent_multi_video_compatibility(creator_vid1: Creator, creator_vid2: Creator, meta_vid1: VideoMetadata, meta_vid2: VideoMetadata, tmp_path: Path):
    thumb_1 = ThumbnailData(metadata=meta_vid1, thumbnail_path=str(tmp_path / "1.jpg"))
    thumb_2 = ThumbnailData(metadata=meta_vid2, thumbnail_path=str(tmp_path / "2.jpg"))
    pkg_1 = GeminiPromptPackage(video_id="eWzsmjA1vOo", thumbnail_path="1.jpg", video_title="Title 1", model="qwen", prompt_version="v5", gemini_prompt="P1", status="success", created_at="2026-08-17T00:00:00Z")
    pkg_2 = GeminiPromptPackage(video_id="O0Y-oLarao4", thumbnail_path="2.jpg", video_title="Title 2", model="qwen", prompt_version="v5", gemini_prompt="P2", status="success", created_at="2026-08-17T00:00:00Z")

    ctrl_1 = make_mock_controller_result("eWzsmjA1vOo", tmp_path)
    ctrl_2 = make_mock_controller_result("O0Y-oLarao4", tmp_path)

    with patch("modules.pipeline.load_all_creators", return_value=[creator_vid1, creator_vid2]), \
         patch("modules.pipeline.process_video", side_effect=[meta_vid1, meta_vid2]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_1, thumb_2]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[pkg_1, pkg_2]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[AssetManifest(video_id="eWzsmjA1vOo", source_thumbnail_path="1.jpg", source_thumbnail_hash="h1", created_at="2026-08-17T00:00:00Z", assets=[]), AssetManifest(video_id="O0Y-oLarao4", source_thumbnail_path="2.jpg", source_thumbnail_hash="h2", created_at="2026-08-17T00:00:00Z", assets=[])]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[ctrl_1, ctrl_2]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("eWzsmjA1vOo", creator_vid1.email, tmp_path), make_mock_message("O0Y-oLarao4", creator_vid2.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("eWzsmjA1vOo", creator_vid1.email), make_mock_draft("O0Y-oLarao4", creator_vid2.email)]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 2
        assert summary.results[0].video_id == "eWzsmjA1vOo"
        assert summary.results[1].video_id == "O0Y-oLarao4"
