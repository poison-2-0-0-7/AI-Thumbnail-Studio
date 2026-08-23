"""
test_orchestrator.py
====================

Production Orchestrator Unit Tests (N.10.1).

Verifies the single production orchestration layer executing the validated pipeline:
M1 -> M2 -> M3 -> Qwen -> P2 -> P5/N.7 -> N.8 -> N.9.

All external AI, network, and OAuth calls (Gemini, TAI, Ollama, Gmail) are fully mocked.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest

from modules.csv_reader import Creator
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    EmailDraftResult,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    PersonalizedMessageInput,
    PersonalizedMessageResult,
    RedesignBlueprint,
    SourceAnalysis,
    StoryUnderstanding,
    ThumbnailData,
    VideoMetadata,
)
from modules.pipeline import PipelineSummary, VideoResult, run_pipeline


# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------


def make_mock_controller_result(vid: str, success: bool, out_dir: Path) -> ControllerExecutionResult:
    final_status = "ACCEPT" if success else "FAIL"
    out_img = out_dir / f"{vid}.png"
    out_img.parent.mkdir(parents=True, exist_ok=True)
    out_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake")

    ba_img = out_dir / vid / f"{vid}_before_after.png"
    ba_img.parent.mkdir(parents=True, exist_ok=True)
    ba_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_ba")

    yt_img = out_dir / vid / f"{vid}_youtube_mockup.png"
    yt_img.parent.mkdir(parents=True, exist_ok=True)
    yt_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake_yt")

    rec = GenerationAttemptRecord(
        attempt_number=1,
        prompt_package_path=f"data/prompt_packages/{vid}.json",
        output_image_path=str(out_img),
        qa_status="PASS" if success else "FAIL",
        qa_score=95.0 if success else 30.0,
        action_taken="ACCEPT" if success else "STOP_FAIL",
        decision_reason="OK" if success else "Generation failed",
        created_at="2026-08-17T00:00:00Z",
    )
    return ControllerExecutionResult(
        schema_version="1.0",
        video_id=vid,
        final_status=final_status,
        selected_attempt=1,
        total_attempts=1,
        final_score=95.0 if success else 30.0,
        final_qa_status="PASS" if success else "FAIL",
        final_image_path=str(out_img),
        before_after_image_path=str(ba_img),
        youtube_mockup_image_path=str(yt_img),
        attempts=[rec],
        summary_reason="OK" if success else "Generation failed",
        completed_at="2026-08-17T00:00:00Z",
    )


def make_mock_personalized_message(vid: str, email: str, uploader: str, title: str, out_dir: Path) -> PersonalizedMessageResult:
    gen_img = out_dir / f"{vid}.png"
    ba_img = out_dir / vid / f"{vid}_before_after.png"
    yt_img = out_dir / vid / f"{vid}_youtube_mockup.png"

    return PersonalizedMessageResult(
        video_id=vid,
        email=email,
        uploader=uploader,
        video_title=title,
        status="SUCCESS",
        subject_line=f"Quick thumbnail idea for {title}",
        message_body=(
            f"Hi {uploader},\n\nYour video '{title}' has a compelling core concept.\n\n"
            "Best,\nAfsar\nAI Thumbnail Studio\n"
            "Portfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
        ),
        personalization_signals_used=["creator_name", "video_title"],
        generated_thumbnail_image_path=str(gen_img),
        before_after_image_path=str(ba_img),
        youtube_mockup_image_path=str(yt_img),
        created_at="2026-08-17T00:00:00Z",
    )


def make_mock_email_draft_result(vid: str, recipient: str, draft_id: str) -> EmailDraftResult:
    return EmailDraftResult(
        video_id=vid,
        recipient_email=recipient,
        subject_line="Quick thumbnail idea for Video",
        status="SUCCESS",
        draft_id=draft_id,
        generated_thumbnail_attached=True,
        original_thumbnail_attached=False,
        before_after_attached=True,
        youtube_mockup_attached=True,
        created_at="2026-08-17T00:00:00Z",
    )


@pytest.fixture
def creator_a() -> Creator:
    return Creator(email="creator_a@example.com", video_url="https://www.youtube.com/watch?v=video_id_01")


@pytest.fixture
def creator_b() -> Creator:
    return Creator(email="creator_b@example.com", video_url="https://www.youtube.com/watch?v=video_id_02")


@pytest.fixture
def meta_a() -> VideoMetadata:
    return VideoMetadata(
        video_id="video_id_01",
        title="Creator A Masterclass",
        uploader="Creator A",
        uploader_id="@creator_a",
        channel_id="channel_a_id",
        status="success",
    )


@pytest.fixture
def meta_b() -> VideoMetadata:
    return VideoMetadata(
        video_id="video_id_02",
        title="Creator B Tutorial",
        uploader="Creator B",
        uploader_id="@creator_b",
        channel_id="channel_b_id",
        status="success",
    )


@pytest.fixture
def thumb_a(meta_a: VideoMetadata, tmp_path: Path) -> ThumbnailData:
    t_path = tmp_path / "thumb_a.jpg"
    t_path.write_bytes(b"fake_jpg_a")
    return ThumbnailData(metadata=meta_a, thumbnail_path=str(t_path))


@pytest.fixture
def thumb_b(meta_b: VideoMetadata, tmp_path: Path) -> ThumbnailData:
    t_path = tmp_path / "thumb_b.jpg"
    t_path.write_bytes(b"fake_jpg_b")
    return ThumbnailData(metadata=meta_b, thumbnail_path=str(t_path))


@pytest.fixture
def prompt_pkg_a(meta_a: VideoMetadata) -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id=meta_a.video_id,
        thumbnail_path="thumb_a.jpg",
        video_title=meta_a.title,
        gemini_prompt="High CTR redesign prompt A",
        created_at="2026-08-17T00:00:00Z",
        status="success",
    )


@pytest.fixture
def prompt_pkg_b(meta_b: VideoMetadata) -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id=meta_b.video_id,
        thumbnail_path="thumb_b.jpg",
        video_title=meta_b.title,
        gemini_prompt="High CTR redesign prompt B",
        created_at="2026-08-17T00:00:00Z",
        status="success",
    )


# ---------------------------------------------------------------------------
# 20 Explicit Orchestrator Test Cases
# ---------------------------------------------------------------------------


def test_01_successful_single_video_execution(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """1. Successful single-video end-to-end execution."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-a-01")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.total_creators == 1
        assert summary.successful_creators == 1
        assert summary.failed_creators == 0
        assert summary.total_drafts_created == 1
        assert len(summary.results) == 1

        r = summary.results[0]
        assert r.is_success is True
        assert r.video_id == "video_id_01"
        assert r.email_draft_result.draft_id == "r-draft-a-01"


def test_02_successful_multi_video_execution(
    creator_a: Creator,
    creator_b: Creator,
    meta_a: VideoMetadata,
    meta_b: VideoMetadata,
    thumb_a: ThumbnailData,
    thumb_b: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    prompt_pkg_b: GeminiPromptPackage,
    tmp_path: Path,
):
    """2. Successful multi-video batch execution."""
    ctrl_a = make_mock_controller_result("video_id_01", True, tmp_path)
    ctrl_b = make_mock_controller_result("video_id_02", True, tmp_path)

    msg_a = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    msg_b = make_mock_personalized_message("video_id_02", creator_b.email, meta_b.uploader, meta_b.title, tmp_path)

    draft_a = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-a")
    draft_b = make_mock_email_draft_result("video_id_02", creator_b.email, "r-draft-b")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[ctrl_a, ctrl_b]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[msg_a, msg_b]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[draft_a, draft_b]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.successful_creators == 2
        assert summary.failed_creators == 0
        assert summary.total_drafts_created == 2


def test_03_stage_ordering(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """3. Verify stages are called in exact sequence: M1 -> M2 -> M3 -> Qwen -> P2 -> P5/N.7 -> N.8 -> N.9."""
    call_order = []

    def mock_m2(*args, **kwargs):
        call_order.append("M2")
        return meta_a

    def mock_m3(*args, **kwargs):
        call_order.append("M3")
        return thumb_a

    def mock_qwen(*args, **kwargs):
        call_order.append("Qwen")
        return prompt_pkg_a

    def mock_p2(*args, **kwargs):
        call_order.append("P2")
        return AssetManifest(video_id=meta_a.video_id, source_thumbnail_path="path", source_thumbnail_hash="h", created_at="2026-08-17")

    def mock_p5(*args, **kwargs):
        call_order.append("P5/N.7")
        return make_mock_controller_result("video_id_01", True, tmp_path)

    def mock_n8(*args, **kwargs):
        call_order.append("N.8")
        return make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)

    def mock_n9(*args, **kwargs):
        call_order.append("N.9")
        return make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-order")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", side_effect=mock_m2), \
         patch("modules.pipeline.process_thumbnail", side_effect=mock_m3), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=mock_qwen), \
         patch("modules.pipeline.process_asset_extraction", side_effect=mock_p2), \
         patch("modules.pipeline.run_controlled_generation", side_effect=mock_p5), \
         patch("modules.pipeline.generate_personalized_message", side_effect=mock_n8), \
         patch("modules.pipeline.create_titan_draft", side_effect=mock_n9):

        run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert call_order == ["M2", "M3", "Qwen", "P2", "P5/N.7", "N.8", "N.9"]


def test_04_data_passed_correctly_between_stages(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """4. Data passed correctly between stages."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-data")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a) as m2_spy, \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a) as m3_spy, \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a) as qwen_spy, \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res) as p5_spy, \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res) as n8_spy, \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res) as n9_spy:

        run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        # Check M2 receives creator
        assert m2_spy.call_args[0][0] == creator_a
        # Check M3 receives meta_a
        assert m3_spy.call_args[0][0] == meta_a
        # Check Qwen receives thumb_a
        assert qwen_spy.call_args[0][0] == thumb_a
        # Check P5 receives video_id
        assert p5_spy.call_args.kwargs["video_id"] == "video_id_01"
        # Check N.8 receives PersonalizedMessageInput
        n8_input: PersonalizedMessageInput = n8_spy.call_args[0][0]
        assert n8_input.video_id == "video_id_01"
        assert n8_input.email == creator_a.email
        assert n8_input.controller_result == ctrl_res
        # Check N.9 receives msg_res
        assert n9_spy.call_args.kwargs["input_data"] == msg_res


def test_05_creator_isolation(
    creator_a: Creator,
    creator_b: Creator,
    meta_a: VideoMetadata,
    meta_b: VideoMetadata,
    thumb_a: ThumbnailData,
    thumb_b: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    prompt_pkg_b: GeminiPromptPackage,
    tmp_path: Path,
):
    """5. Creator isolation: state is not shared between creator iterations."""
    ctrl_a = make_mock_controller_result("video_id_01", True, tmp_path)
    ctrl_b = make_mock_controller_result("video_id_02", True, tmp_path)

    msg_a = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    msg_b = make_mock_personalized_message("video_id_02", creator_b.email, meta_b.uploader, meta_b.title, tmp_path)

    draft_a = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-a")
    draft_b = make_mock_email_draft_result("video_id_02", creator_b.email, "r-draft-b")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[ctrl_a, ctrl_b]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[msg_a, msg_b]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[draft_a, draft_b]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        res_a, res_b = summary.results
        assert res_a.video_id != res_b.video_id
        assert res_a.creator_email != res_b.creator_email
        assert res_a.personalized_message_result != res_b.personalized_message_result
        assert res_a.email_draft_result != res_b.email_draft_result


def test_06_video_id_isolation(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """6. Video ID isolation: N.8 and N.9 receive and produce exact matching video_id."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-vid")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        res = summary.results[0]
        assert res.video_id == "video_id_01"
        assert res.personalized_message_result.video_id == "video_id_01"
        assert res.email_draft_result.video_id == "video_id_01"


def test_07_recipient_isolation(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """7. Recipient isolation: email matches current creator email across N.8 and N.9."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-rec")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        res = summary.results[0]
        assert res.creator_email == "creator_a@example.com"
        assert res.personalized_message_result.email == "creator_a@example.com"
        assert res.email_draft_result.recipient_email == "creator_a@example.com"


def test_08_personalized_message_isolation(
    creator_a: Creator,
    creator_b: Creator,
    meta_a: VideoMetadata,
    meta_b: VideoMetadata,
    thumb_a: ThumbnailData,
    thumb_b: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    prompt_pkg_b: GeminiPromptPackage,
    tmp_path: Path,
):
    """8. Personalized message isolation: message for Creator A != message for Creator B."""
    ctrl_a = make_mock_controller_result("video_id_01", True, tmp_path)
    ctrl_b = make_mock_controller_result("video_id_02", True, tmp_path)

    msg_a = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    msg_b = make_mock_personalized_message("video_id_02", creator_b.email, meta_b.uploader, meta_b.title, tmp_path)

    draft_a = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-a")
    draft_b = make_mock_email_draft_result("video_id_02", creator_b.email, "r-draft-b")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", side_effect=[thumb_a, thumb_b]), \
         patch("modules.pipeline.process_qwen_prompt", side_effect=[prompt_pkg_a, prompt_pkg_b]), \
         patch("modules.pipeline.run_controlled_generation", side_effect=[ctrl_a, ctrl_b]), \
         patch("modules.pipeline.generate_personalized_message", side_effect=[msg_a, msg_b]), \
         patch("modules.pipeline.create_titan_draft", side_effect=[draft_a, draft_b]):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        body_a = summary.results[0].personalized_message_result.message_body
        body_b = summary.results[1].personalized_message_result.message_body
        assert body_a != body_b
        assert "Creator A" in body_a
        assert "Creator B" in body_b


def test_09_artifact_isolation(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """9. Artifact isolation: generated thumbnail, before/after, mockup belong strictly to current video_id."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-art")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        res = summary.results[0]
        assert "video_id_01.png" in res.generated_thumbnail_path
        assert "video_id_01_before_after.png" in res.before_after_path
        assert "video_id_01_youtube_mockup.png" in res.youtube_mockup_path


def test_10_thumbnail_role_isolation(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """10. Thumbnail role isolation: generated thumbnail != original thumbnail."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-role")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        res = summary.results[0]
        assert res.generated_thumbnail_path != thumb_a.thumbnail_path
        assert res.email_draft_result.generated_thumbnail_attached is True
        assert res.email_draft_result.original_thumbnail_attached is False


def test_11_generated_thumbnail_is_passed_to_n9(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """11. Generated thumbnail is passed to N.9 and attached."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-11")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.results[0].email_draft_result.generated_thumbnail_attached is True


def test_12_before_after_is_passed_to_n9(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """12. Before/After comparison image is passed to N.9 and attached."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-12")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.results[0].email_draft_result.before_after_attached is True


def test_13_youtube_mockup_is_passed_to_n9(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """13. YouTube homepage mockup image is passed to N.9 and attached."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-13")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.results[0].email_draft_result.youtube_mockup_attached is True


def test_14_stage_failure_handling(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """14. Stage failure handling: failure recorded with failed stage name and error message."""
    ctrl_res = make_mock_controller_result("video_id_01", False, tmp_path)

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.successful_creators == 0
        assert summary.failed_creators == 1
        res = summary.results[0]
        assert res.is_success is False
        assert res.failed_stage == "Gemini"
        assert "Controlled generation failed" in res.error_message


def test_15_downstream_stages_not_called_after_required_failure(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """15. Downstream stages (N.8, N.9) are NOT called after upstream failure."""
    ctrl_res = make_mock_controller_result("video_id_01", False, tmp_path)

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message") as mock_n8, \
         patch("modules.pipeline.create_titan_draft") as mock_n9:

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.failed_creators == 1
        mock_n8.assert_not_called()
        mock_n9.assert_not_called()


def test_16_unrelated_creator_continues_after_recoverable_failure(
    creator_a: Creator,
    creator_b: Creator,
    meta_a: VideoMetadata,
    meta_b: VideoMetadata,
    thumb_b: ThumbnailData,
    prompt_pkg_b: GeminiPromptPackage,
    tmp_path: Path,
):
    """16. Unrelated creator continues processing after previous creator fails."""
    err_meta_a = VideoMetadata(
        video_id="video_id_01",
        title="",
        uploader="",
        uploader_id="",
        channel_id="",
        status="error",
        error_message="Private video",
    )
    ctrl_b = make_mock_controller_result("video_id_02", True, tmp_path)
    msg_b = make_mock_personalized_message("video_id_02", creator_b.email, meta_b.uploader, meta_b.title, tmp_path)
    draft_b = make_mock_email_draft_result("video_id_02", creator_b.email, "r-draft-b-cont")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a, creator_b]), \
         patch("modules.pipeline.process_video", side_effect=[err_meta_a, meta_b]), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_b), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_b), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_b), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_b), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_b):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.total_creators == 2
        assert summary.failed_creators == 1
        assert summary.successful_creators == 1

        res_a, res_b = summary.results
        assert res_a.failed_stage == "M2"
        assert res_b.is_success is True


def test_17_gmail_draft_creation(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """17. Gmail draft creation produces valid draft_id and total_drafts_created count."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-id-999")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert summary.total_drafts_created == 1
        assert summary.results[0].email_draft_result.draft_id == "r-draft-id-999"


def test_18_gmail_send_is_never_called():
    """18. Verify Gmail send operation (`users.messages.send`) is never imported or called in orchestrator."""
    import modules.pipeline as pipeline_mod
    import modules.email_drafter as drafter_mod

    # Inspect module attributes for send
    for mod in (pipeline_mod, drafter_mod):
        for attr in dir(mod):
            assert "send_email" not in attr.lower() or "draft" in attr.lower()
            assert "messages_send" not in attr.lower()

    # Read email_drafter.py source to enforce absence of send endpoint
    drafter_code = Path("modules/email_drafter.py").read_text(encoding="utf-8")
    assert "/messages/send" not in drafter_code
    assert "messages().send" not in drafter_code


def test_19_existing_artifacts_respected(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """19. Existing artifacts and force_refresh flags are respected."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-19")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a) as mock_qwen, \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res) as mock_ctrl, \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        run_pipeline(csv_path="dummy.csv", force_refresh=True, package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert mock_qwen.call_args.kwargs["force_refresh"] is True
        assert mock_ctrl.call_args.kwargs["force_refresh"] is True


def test_20_execution_result_is_correct(
    creator_a: Creator,
    meta_a: VideoMetadata,
    thumb_a: ThumbnailData,
    prompt_pkg_a: GeminiPromptPackage,
    tmp_path: Path,
):
    """20. Execution result model VideoResult and PipelineSummary are completely populated."""
    ctrl_res = make_mock_controller_result("video_id_01", True, tmp_path)
    msg_res = make_mock_personalized_message("video_id_01", creator_a.email, meta_a.uploader, meta_a.title, tmp_path)
    draft_res = make_mock_email_draft_result("video_id_01", creator_a.email, "r-draft-20")

    with patch("modules.pipeline.load_all_creators", return_value=[creator_a]), \
         patch("modules.pipeline.process_video", return_value=meta_a), \
         patch("modules.pipeline.process_thumbnail", return_value=thumb_a), \
         patch("modules.pipeline.process_qwen_prompt", return_value=prompt_pkg_a), \
         patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
         patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
         patch("modules.pipeline.create_titan_draft", return_value=draft_res):

        summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

        assert isinstance(summary, PipelineSummary)
        assert summary.total_creators == 1
        assert summary.successful_creators == 1
        assert summary.failed_creators == 0
        assert summary.total_drafts_created == 1
        assert summary.duration_seconds >= 0.0

        r: VideoResult = summary.results[0]
        assert r.video_id == "video_id_01"
        assert r.creator_email == creator_a.email
        assert r.video_url == creator_a.video_url
        assert r.m1_status is True
        assert r.m2_status is True
        assert r.m3_status is True
        assert r.qwen_status is True
        assert r.gemini_status is True
        assert r.n8_status is True
        assert r.n9_status is True
        assert r.failed_stage is None
        assert r.error_message is None
        assert r.generated_thumbnail_path is not None
        assert r.before_after_path is not None
        assert r.youtube_mockup_path is not None
        assert r.controller_result == ctrl_res
        assert r.personalized_message_result == msg_res
        assert r.email_draft_result == draft_res
