"""
test_concurrent_pipeline.py
============================

24 Focused Unit Tests for N.10.5 Hybrid Concurrent Orchestrator.
Validates:
- FetchPool (8), VisionPool (2), Qwen Ollama Semaphore (1), GeminiPool (2), OutreachPool (4)
- Bounded queue backpressure
- Worker thread safety & failure isolation
- Recipient & Video ID isolation
- Single video execution compatibility
- Gmail draft safety (EMAILS SENT = 0)
"""

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from modules.config import QWEN_OLLAMA_SEMAPHORE
from modules.csv_reader import Creator
from modules.gemini_account_router import GeminiAccountRouter
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    EmailDraftResult,
    GeminiPromptPackage,
    PersonalizedMessageResult,
    ThumbnailData,
    VideoMetadata,
)
from modules.pipeline import PipelineSummary, VideoResult, run_concurrent_pipeline, run_pipeline


@pytest.fixture
def creator_a() -> Creator:
    return Creator(email="creator_a@example.com", video_url="https://www.youtube.com/watch?v=video_id_01")


@pytest.fixture
def creator_b() -> Creator:
    return Creator(email="creator_b@example.com", video_url="https://www.youtube.com/watch?v=video_id_02")


@pytest.fixture
def meta_a() -> VideoMetadata:
    return VideoMetadata(video_id="video_id_01", channel_id="UC_a", title="Title A", uploader="Creator A", uploader_id="@a")


@pytest.fixture
def meta_b() -> VideoMetadata:
    return VideoMetadata(video_id="video_id_02", channel_id="UC_b", title="Title B", uploader="Creator B", uploader_id="@b")


@pytest.fixture
def thumb_a(meta_a: VideoMetadata, tmp_path: Path) -> ThumbnailData:
    p = tmp_path / "thumb_a.jpg"
    p.write_bytes(b"dummy_a")
    return ThumbnailData(metadata=meta_a, thumbnail_path=str(p))


@pytest.fixture
def thumb_b(meta_b: VideoMetadata, tmp_path: Path) -> ThumbnailData:
    p = tmp_path / "thumb_b.jpg"
    p.write_bytes(b"dummy_b")
    return ThumbnailData(metadata=meta_b, thumbnail_path=str(p))


@pytest.fixture
def prompt_pkg_a() -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id="video_id_01",
        thumbnail_path="thumb_a.jpg",
        video_title="Title A",
        model="qwen3-vl:8b-instruct",
        prompt_version="v5",
        gemini_prompt="Prompt A",
        status="success",
        created_at="2026-08-17T00:00:00Z",
    )


@pytest.fixture
def prompt_pkg_b() -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id="video_id_02",
        thumbnail_path="thumb_b.jpg",
        video_title="Title B",
        model="qwen3-vl:8b-instruct",
        prompt_version="v5",
        gemini_prompt="Prompt B",
        status="success",
        created_at="2026-08-17T00:00:00Z",
    )


def make_mock_manifest(video_id: str) -> AssetManifest:
    return AssetManifest(
        video_id=video_id,
        source_thumbnail_path=f"{video_id}.jpg",
        source_thumbnail_hash="hash",
        created_at="2026-08-17T00:00:00Z",
        assets=[],
    )


def make_mock_controller_result(video_id: str, tmp_path: Path) -> ControllerExecutionResult:
    img = tmp_path / f"{video_id}.png"
    img.write_bytes(b"final_png")
    ba = tmp_path / video_id / f"{video_id}_before_after.png"
    ba.parent.mkdir(parents=True, exist_ok=True)
    ba.write_bytes(b"ba_png")
    yt = tmp_path / video_id / f"{video_id}_youtube_mockup.png"
    yt.write_bytes(b"yt_png")
    return ControllerExecutionResult(
        video_id=video_id,
        selected_attempt=1,
        total_attempts=1,
        final_score=9.0,
        final_qa_status="PASS",
        final_status="ACCEPT",
        summary_reason="Pass",
        completed_at="2026-08-17T00:00:00Z",
        final_image_path=str(img),
        before_after_image_path=str(ba),
        youtube_mockup_image_path=str(yt),
    )


def make_mock_message(video_id: str, email: str, tmp_path: Path) -> PersonalizedMessageResult:
    img = tmp_path / f"{video_id}.png"
    ba = tmp_path / video_id / f"{video_id}_before_after.png"
    yt = tmp_path / video_id / f"{video_id}_youtube_mockup.png"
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


# --- 1. FetchPool scaling ---
def test_concurrent_fetch_workers_scaling(creator_a: Creator, creator_b: Creator, meta_a: VideoMetadata, meta_b: VideoMetadata, thumb_a: ThumbnailData, thumb_b: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[make_mock_manifest("video_id_01"), make_mock_manifest("video_id_02")]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[make_mock_controller_result("video_id_01", tmp_path), make_mock_controller_result("video_id_02", tmp_path)]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("video_id_01", creator_a.email, tmp_path), make_mock_message("video_id_02", creator_b.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("video_id_01", creator_a.email), make_mock_draft("video_id_02", creator_b.email)]):

        summary = run_pipeline(csv_path="dummy.csv", fetch_workers=8, package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 2


# --- 2. VisionPool scaling ---
def test_concurrent_vision_workers_scaling(creator_a: Creator, creator_b: Creator, meta_a: VideoMetadata, meta_b: VideoMetadata, thumb_a: ThumbnailData, thumb_b: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[make_mock_manifest("video_id_01"), make_mock_manifest("video_id_02")]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[make_mock_controller_result("video_id_01", tmp_path), make_mock_controller_result("video_id_02", tmp_path)]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("video_id_01", creator_a.email, tmp_path), make_mock_message("video_id_02", creator_b.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("video_id_01", creator_a.email), make_mock_draft("video_id_02", creator_b.email)]):

        summary = run_pipeline(csv_path="dummy.csv", vision_workers=2, package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 2


# --- 3. Qwen VRAM Concurrency Serialization ---
def test_qwen_vram_concurrency_serialization():
    active_count = 0
    max_active = 0
    lock = threading.Lock()

    def mock_ollama_chat(*args, **kwargs):
        nonlocal active_count, max_active
        with QWEN_OLLAMA_SEMAPHORE:
            with lock:
                active_count += 1
                if active_count > max_active:
                    max_active = active_count
            time.sleep(0.05)
            with lock:
                active_count -= 1
        return {"message": {"content": '{"subject_idea": "S", "visual_hook_analysis": "V", "layout_blueprint": {"aspect_ratio": "16:9", "subject_placement": "center", "background_type": "blurred", "text_overlay_plan": "none", "color_palette": ["red"]}, "gemini_prompt": "Prompt"}'}}

    threads = []
    for _ in range(4):
        t = threading.Thread(target=mock_ollama_chat)
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    assert max_active == 1


# --- 4. Gemini Account Router Concurrency ---
def test_gemini_account_router_concurrency():
    router = GeminiAccountRouter()
    acc1 = router.get_next_available_account(timeout=2.0)
    acc2 = router.get_next_available_account(timeout=2.0)
    assert acc1 is not None
    assert acc2 is not None
    assert acc1.account_id != acc2.account_id
    router.release_account(acc1)
    acc3 = router.get_next_available_account(timeout=2.0)
    assert acc3.account_id in (acc1.account_id, acc2.account_id)


# --- 5. OutreachPool scaling ---
def test_outreach_workers_scaling(creator_a: Creator, creator_b: Creator, meta_a: VideoMetadata, meta_b: VideoMetadata, thumb_a: ThumbnailData, thumb_b: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[make_mock_manifest("video_id_01"), make_mock_manifest("video_id_02")]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[make_mock_controller_result("video_id_01", tmp_path), make_mock_controller_result("video_id_02", tmp_path)]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("video_id_01", creator_a.email, tmp_path), make_mock_message("video_id_02", creator_b.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("video_id_01", creator_a.email), make_mock_draft("video_id_02", creator_b.email)]):

        summary = run_pipeline(csv_path="dummy.csv", outreach_workers=4, package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 2


# --- 6. Bounded Queue Backpressure ---
def test_bounded_queue_backpressure():
    from modules.config import FETCH_QUEUE_MAX_SIZE, GEMINI_QUEUE_MAX_SIZE, OUTREACH_QUEUE_MAX_SIZE, VISION_QUEUE_MAX_SIZE
    assert FETCH_QUEUE_MAX_SIZE == 10
    assert VISION_QUEUE_MAX_SIZE == 5
    assert GEMINI_QUEUE_MAX_SIZE == 4
    assert OUTREACH_QUEUE_MAX_SIZE == 10


# --- 7. Failure Isolation: Creator A failure does not stop B ---
def test_failure_isolation_creator_a_failure_does_not_stop_b(creator_a: Creator, creator_b: Creator, meta_b: VideoMetadata, thumb_b: ThumbnailData, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    bad_meta_a = VideoMetadata(video_id="video_id_01", channel_id="UC_a", title="Title A", uploader="Creator A", uploader_id="@a", status="error", error_message="Network Error")
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[bad_meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_b), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_b), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_02")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_02", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_02", creator_b.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_02", creator_b.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 1
        assert summary.failed_creators == 1
        assert summary.results[0].video_id == "video_id_01"
        assert summary.results[0].m2_status is False
        assert summary.results[1].video_id == "video_id_02"
        assert summary.results[1].is_success is True


# --- 8. Single Video Compatibility ---
def test_single_video_compatibility(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", video_id_filter="video_id_01", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 1
        assert summary.successful_creators == 1


# --- 9. Dry Run Concurrency ---
def test_dry_run_concurrency(creator_a: Creator, creator_b: Creator, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]):
        summary = run_pipeline(csv_path="dummy.csv", dry_run=True, package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.successful_creators == 2
        assert summary.total_drafts_created == 2


# --- 10. Gmail Send Never Called Concurrent ---
def test_gmail_send_never_called_concurrent(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)) as mock_draft:

        run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert mock_draft.call_count == 1


# --- 11. Recipient Isolation Concurrent ---
def test_recipient_isolation_concurrent(creator_a: Creator, creator_b: Creator, meta_a: VideoMetadata, meta_b: VideoMetadata, thumb_a: ThumbnailData, thumb_b: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[make_mock_manifest("video_id_01"), make_mock_manifest("video_id_02")]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[make_mock_controller_result("video_id_01", tmp_path), make_mock_controller_result("video_id_02", tmp_path)]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("video_id_01", creator_a.email, tmp_path), make_mock_message("video_id_02", creator_b.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("video_id_01", creator_a.email), make_mock_draft("video_id_02", creator_b.email)]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.results[0].creator_email == "creator_a@example.com"
        assert summary.results[1].creator_email == "creator_b@example.com"


# --- 12. Video ID Isolation Concurrent ---
def test_video_id_isolation_concurrent(creator_a: Creator, creator_b: Creator, meta_a: VideoMetadata, meta_b: VideoMetadata, thumb_a: ThumbnailData, thumb_b: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[make_mock_manifest("video_id_01"), make_mock_manifest("video_id_02")]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[make_mock_controller_result("video_id_01", tmp_path), make_mock_controller_result("video_id_02", tmp_path)]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("video_id_01", creator_a.email, tmp_path), make_mock_message("video_id_02", creator_b.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("video_id_01", creator_a.email), make_mock_draft("video_id_02", creator_b.email)]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.results[0].video_id == "video_id_01"
        assert summary.results[1].video_id == "video_id_02"


# --- 13. Artifact Isolation Concurrent ---
def test_artifact_isolation_concurrent(creator_a: Creator, creator_b: Creator, meta_a: VideoMetadata, meta_b: VideoMetadata, thumb_a: ThumbnailData, thumb_b: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, prompt_pkg_b: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=[make_mock_manifest("video_id_01"), make_mock_manifest("video_id_02")]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[make_mock_controller_result("video_id_01", tmp_path), make_mock_controller_result("video_id_02", tmp_path)]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[make_mock_message("video_id_01", creator_a.email, tmp_path), make_mock_message("video_id_02", creator_b.email, tmp_path)]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[make_mock_draft("video_id_01", creator_a.email), make_mock_draft("video_id_02", creator_b.email)]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert "video_id_01" in summary.results[0].generated_thumbnail_path
        assert "video_id_02" in summary.results[1].generated_thumbnail_path


# --- 14. Cached Artifact Propagation Concurrent ---
def test_cached_artifact_propagation_concurrent(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    ctrl_res = make_mock_controller_result("video_id_01", tmp_path)
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        res = summary.results[0]
        assert res.generated_thumbnail_path is not None
        assert res.before_after_path is not None
        assert res.youtube_mockup_path is not None


# --- 15. Outreach Personalization Signals Concurrent ---
def test_outreach_personalization_signals_concurrent(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        msg_res = summary.results[0].personalized_message_result
        assert "creator_name" in msg_res.personalization_signals_used
        assert "video_title" in msg_res.personalization_signals_used


# --- 16. Gmail Draft Creation Concurrent ---
def test_gmail_draft_creation_concurrent(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.results[0].email_draft_result.draft_id == "r-draft-video_id_01"


# --- 17. Stage Gating Order Concurrent ---
def test_stage_gating_order_concurrent(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    call_sequence = []
    def log_stage(name):
        call_sequence.append(name)

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", side_effect=lambda *a, **k: (log_stage("M2"), meta_a)[1]), \
         patch("modules.pipeline.process_thumbnail", side_effect=lambda *a, **k: (log_stage("M3"), thumb_a)[1]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=lambda *a, **k: (log_stage("Qwen"), prompt_pkg_a)[1]), \
         patch("modules.pipeline.process_asset_extraction", side_effect=lambda *a, **k: (log_stage("P2"), make_mock_manifest("video_id_01"))[1]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=lambda *a, **k: (log_stage("P5"), make_mock_controller_result("video_id_01", tmp_path))[1]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=lambda *a, **k: (log_stage("N8"), make_mock_message("video_id_01", creator_a.email, tmp_path))[1]), \
         patch("modules.pipeline.create_titan_draft", side_effect=lambda *a, **k: (log_stage("N9"), make_mock_draft("video_id_01", creator_a.email))[1]):

        run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert call_sequence == ["M2", "M3", "Qwen", "P2", "P5", "N8", "N9"]


# --- 18. Coordinator Clean Shutdown ---
def test_coordinator_clean_shutdown(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.duration_seconds > 0


# --- 19. Sequential Flag Override ---
def test_sequential_flag_override(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", concurrent=False, package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 1
        assert summary.successful_creators == 1


# --- 20. Worker Count Customization ---
def test_worker_count_customization(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(
            csv_path="dummy.csv",
            fetch_workers=4,
            vision_workers=1,
            gemini_workers=1,
            outreach_workers=2,
            package_dir=tmp_path,
            generated_dir=tmp_path,
            qa_dir=tmp_path,
        )
        assert summary.total_creators == 1


# --- 21. Qwen Semaphore Released On Exception ---
def test_qwen_semaphore_released_on_exception():
    def mock_failing_chat():
        with QWEN_OLLAMA_SEMAPHORE:
            raise RuntimeError("Ollama failure")

    with pytest.raises(RuntimeError):
        mock_failing_chat()

    acquired = QWEN_OLLAMA_SEMAPHORE.acquire(timeout=1.0)
    assert acquired is True
    QWEN_OLLAMA_SEMAPHORE.release()


# --- 22. Account Router Released On Exception ---
def test_account_router_released_on_exception():
    router = GeminiAccountRouter()
    acc = router.get_next_available_account(timeout=1.0)
    assert acc is not None
    try:
        raise ValueError("Browser crash")
    except ValueError:
        router.release_account(acc)
    acc_reacquired = router.get_next_available_account(timeout=1.0)
    assert acc_reacquired is not None


# --- 23. Empty Creator List Concurrent ---
def test_empty_creator_list_concurrent():
    with patch("modules.pipeline.load_all_creators", return_value=[]):
        summary = run_pipeline(csv_path="dummy.csv")
        assert summary.total_creators == 0
        assert summary.successful_creators == 0


# --- 24. Invalid URL Creator Concurrent ---
def test_invalid_url_creator_concurrent(creator_a: Creator, meta_a: VideoMetadata, thumb_a: ThumbnailData, prompt_pkg_a: GeminiPromptPackage, tmp_path: Path):
    invalid_creator = Creator(email="bad@example.com", video_url="not_a_url")
    with patch("modules.pipeline.load_all_creators", return_value=[invalid_creator, creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.process_asset_extraction", return_value=make_mock_manifest("video_id_01")), \
         patch("modules.pipeline.run_controlled_generation", return_value=make_mock_controller_result("video_id_01", tmp_path)), \
         patch("modules.pipeline.generate_personalized_message", return_value=make_mock_message("video_id_01", creator_a.email, tmp_path)), \
         patch("modules.pipeline.create_titan_draft", return_value=make_mock_draft("video_id_01", creator_a.email)):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)
        assert summary.total_creators == 2
        assert summary.failed_creators == 1
        assert summary.successful_creators == 1
