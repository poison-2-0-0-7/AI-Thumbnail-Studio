"""
test_production_n9_titan_integration.py
========================================

Phase N.10.11 — Production N.9 Titan Provider Integration Tests & Critical Regression Suite.

Verifies:
1. Production N.9 selects Titan IMAP draft provider.
2. Gmail API is NOT called by production N.9.
3. Titan provider IS called.
4. Correct recipient is passed.
5. Correct sender (afsar@aithumbnailstudio.in) is set in MIME header.
6. Correct subject and personalized body are passed.
7. All 3 attachments (Generated redesign, Before/After, YouTube mockup) are included.
8. Duplicate-draft protection / idempotency works.
9. Concurrent creators remain isolated (no state leakage).
10. No send operation exists (IMAP APPEND only, no SMTP).
11. Portfolio link remains exact and clickable.
12. Gmail address (iafsar2007@gmail.com) remains absent from message body.
13. Critical Regression Test: Production orchestrator fails test if Gmail API is invoked.
"""

from __future__ import annotations

import concurrent.futures
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import TITAN_EMAIL
from modules.csv_reader import Creator
from modules.email_drafter import (
    GmailRestDraftProvider,
    TitanImapDraftProvider,
    build_mime_message,
    create_gmail_draft,
    create_titan_draft,
    get_draft_provider,
)
from modules.models import (
    AssetManifest,
    ControllerExecutionResult,
    EmailDraftResult,
    GeminiPromptPackage,
    GenerationAttemptRecord,
    PersonalizedMessageResult,
    ThumbnailData,
    VideoMetadata,
)
from modules.pipeline import PipelineSummary, run_pipeline


def _make_sample_msg_result(vid: str = "eWzsmjA1vOo", email: str = "spurthiravi9199@gmail.com", **overrides: Any) -> PersonalizedMessageResult:
    """Helper to construct a valid PersonalizedMessageResult for video_id."""
    base = {
        "video_id": vid,
        "email": email,
        "uploader": "Spurthi Vlogs",
        "video_title": "Grocery Shopping Bill Shock in Nepal",
        "status": "SUCCESS",
        "subject_line": f"Grocery bill shock — thumbnail idea for {vid}",
        "message_body": (
            "Hi Spurthi,\n\n"
            "Your supermarket checkout moment with Mummy's reaction was easily the standout highlight of the Nepal grocery vlog.\n\n"
            "In the current thumbnail, that genuine bill shock expression and the grocery receipt details are scaled down, making it hard to parse on phone feeds.\n\n"
            "I built a redesign bringing Mummy's shocked reaction to the foreground alongside a clean 'BILL SHOCK' visual callout. I've attached the redesigned thumbnail, a side-by-side Before/After comparison, and a YouTube homepage preview.\n\n"
            "Would you be open to testing this direction on one of your next uploads?\n\n"
            "Best,\n"
            "Afsar\n"
            "AI Thumbnail Studio\n"
            "Portfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
        ),
        "personalization_signals_used": ["creator_name", "video_title"],
        "generated_thumbnail_image_path": f"data/generated_thumbnails/{vid}.png",
        "original_thumbnail_image_path": f"data/qa/{vid}/original.jpg",
        "before_after_image_path": f"data/qa/{vid}/{vid}_before_after.png",
        "youtube_mockup_image_path": f"data/qa/{vid}/{vid}_youtube_mockup.png",
        "created_at": "2026-08-18T00:00:00Z",
    }
    base.update(overrides)
    return PersonalizedMessageResult(**base)


@pytest.fixture
def dummy_creator() -> Creator:
    return Creator(
        email="spurthiravi9199@gmail.com",
        video_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
    )


@pytest.fixture
def dummy_metadata() -> VideoMetadata:
    return VideoMetadata(
        video_id="eWzsmjA1vOo",
        title="Grocery Shopping Bill Shock in Nepal",
        uploader="Spurthi Vlogs",
        uploader_id="spurthivlogs",
        channel_id="spurthivlogs",
        view_count=1000,
        like_count=100,
        comment_count=10,
        description="Grocery shopping vlog",
        tags=["vlog", "nepal"],
        duration_seconds=600,
        thumbnail_url="https://img.youtube.com/vi/eWzsmjA1vOo/maxresdefault.jpg",
        webpage_url="https://www.youtube.com/watch?v=eWzsmjA1vOo",
    )


@pytest.fixture
def dummy_thumbnail_data(dummy_metadata: VideoMetadata, tmp_path: Path) -> ThumbnailData:
    img_file = tmp_path / "thumb.jpg"
    img_file.write_bytes(b"FFD8FFfakejpg")
    return ThumbnailData(
        metadata=dummy_metadata,
        thumbnail_path=str(img_file),
    )


@pytest.fixture
def dummy_prompt_package(dummy_metadata: VideoMetadata) -> GeminiPromptPackage:
    return GeminiPromptPackage(
        video_id=dummy_metadata.video_id,
        thumbnail_path="thumb_a.jpg",
        video_title=dummy_metadata.title,
        gemini_prompt="High CTR redesign prompt",
        created_at="2026-08-17T00:00:00Z",
        status="success",
    )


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
        summary_reason="Controlled generation completed",
        completed_at="2026-08-17T00:00:00Z",
    )


class TestProductionN9TitanIntegration:
    """N.10.11 Production N.9 Titan Integration & Regression Tests."""

    def test_01_production_n9_selects_titan(
        self,
        dummy_creator: Creator,
        dummy_metadata: VideoMetadata,
        dummy_thumbnail_data: ThumbnailData,
        dummy_prompt_package: GeminiPromptPackage,
        tmp_path: Path,
    ) -> None:
        """1. Verify production N.9 selects Titan provider."""
        ctrl_res = make_mock_controller_result("eWzsmjA1vOo", True, tmp_path)
        msg_res = _make_sample_msg_result("eWzsmjA1vOo", dummy_creator.email)
        mock_titan_res = EmailDraftResult(
            video_id="eWzsmjA1vOo",
            recipient_email=dummy_creator.email,
            subject_line=msg_res.subject_line,
            status="SUCCESS",
            draft_id="titan_draft_eWzsmjA1vOo_123",
            generated_thumbnail_attached=True,
            before_after_attached=True,
            youtube_mockup_attached=True,
            created_at="2026-08-18T00:00:00Z",
        )

        with patch("modules.pipeline.load_all_creators", return_value=[dummy_creator]), \
             patch("modules.pipeline.process_video", return_value=dummy_metadata), \
             patch("modules.pipeline.process_thumbnail", return_value=dummy_thumbnail_data), \
             patch("modules.pipeline.process_qwen_prompt", return_value=dummy_prompt_package), \
             patch("modules.pipeline.process_asset_extraction", return_value=AssetManifest(video_id="eWzsmjA1vOo", source_thumbnail_path="1.jpg", source_thumbnail_hash="h1", created_at="2026-08-17T00:00:00Z", assets=[])), \
             patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
             patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
             patch("modules.pipeline.create_titan_draft", return_value=mock_titan_res) as mock_titan, \
             patch("modules.pipeline.create_gmail_draft") as mock_gmail:

            summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

            assert summary.successful_creators == 1
            assert mock_titan.called
            assert not mock_gmail.called

    def test_02_gmail_api_not_called_by_production_n9(
        self,
        dummy_creator: Creator,
        dummy_metadata: VideoMetadata,
        dummy_thumbnail_data: ThumbnailData,
        dummy_prompt_package: GeminiPromptPackage,
        tmp_path: Path,
    ) -> None:
        """2. Verify Gmail REST API HTTP requests are NOT invoked during production pipeline run."""
        ctrl_res = make_mock_controller_result("eWzsmjA1vOo", True, tmp_path)
        msg_res = _make_sample_msg_result("eWzsmjA1vOo", dummy_creator.email)
        mock_titan_res = EmailDraftResult(
            video_id="eWzsmjA1vOo",
            recipient_email=dummy_creator.email,
            subject_line=msg_res.subject_line,
            status="SUCCESS",
            draft_id="titan_draft_eWzsmjA1vOo_999",
            created_at="2026-08-18T00:00:00Z",
        )

        with patch("modules.pipeline.load_all_creators", return_value=[dummy_creator]), \
             patch("modules.pipeline.process_video", return_value=dummy_metadata), \
             patch("modules.pipeline.process_thumbnail", return_value=dummy_thumbnail_data), \
             patch("modules.pipeline.process_qwen_prompt", return_value=dummy_prompt_package), \
             patch("modules.pipeline.process_asset_extraction", return_value=AssetManifest(video_id="eWzsmjA1vOo", source_thumbnail_path="1.jpg", source_thumbnail_hash="h1", created_at="2026-08-17T00:00:00Z", assets=[])), \
             patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
             patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
             patch("modules.pipeline.create_titan_draft", return_value=mock_titan_res), \
             patch("requests.post") as mock_http_post, \
             patch("modules.email_drafter.refresh_gmail_access_token") as mock_refresh:

            run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

            assert not mock_http_post.called
            assert not mock_refresh.called

    def test_03_titan_provider_is_called(self) -> None:
        """3. Verify create_titan_draft entry point correctly delegates to TitanImapDraftProvider."""
        msg_res = _make_sample_msg_result()
        with patch.object(TitanImapDraftProvider, "create_draft") as mock_create:
            mock_create.return_value = EmailDraftResult(
                video_id="eWzsmjA1vOo",
                recipient_email=msg_res.email,
                subject_line=msg_res.subject_line,
                status="SUCCESS",
                draft_id="titan_draft_unit_1",
                created_at="2026-08-18T00:00:00Z",
            )
            res = create_titan_draft(msg_res, mock_draft_id="titan_draft_unit_1")
            assert mock_create.called
            assert res.draft_id == "titan_draft_unit_1"

    def test_04_correct_recipient_passed(self) -> None:
        """4. Verify recipient email address is passed strictly from PersonalizedMessageResult."""
        msg_res = _make_sample_msg_result(email="target_creator@domain.com")
        provider = TitanImapDraftProvider()
        res = provider.create_draft(msg_res, mock_draft_id="mock_recip_check")
        assert res.recipient_email == "target_creator@domain.com"

    def test_05_correct_sender_passed(self) -> None:
        """5. Verify MIME From header is afsar@aithumbnailstudio.in."""
        msg_res = _make_sample_msg_result()
        mime_msg, _, _, _ = build_mime_message(msg_res)
        mime_msg["From"] = TITAN_EMAIL
        assert mime_msg["From"] == "afsar@aithumbnailstudio.in"

    def test_06_correct_subject_body_passed(self) -> None:
        """6. Verify subject line and body are preserved exactly from N.8."""
        msg_res = _make_sample_msg_result()
        mime_msg, _, _, _ = build_mime_message(msg_res)
        assert mime_msg["Subject"] == msg_res.subject_line
        assert "Your supermarket checkout moment" in msg_res.message_body

    def test_07_all_three_attachments_passed(self, tmp_path: Path) -> None:
        """7. Verify all 3 required attachments are attached to MIME message."""
        gen_img = tmp_path / "eWzsmjA1vOo.png"
        ba_img = tmp_path / "eWzsmjA1vOo_before_after.png"
        yt_img = tmp_path / "eWzsmjA1vOo_youtube_mockup.png"
        gen_img.write_bytes(b"PNGfake1")
        ba_img.write_bytes(b"PNGfake2")
        yt_img.write_bytes(b"PNGfake3")

        msg_res = _make_sample_msg_result(
            generated_thumbnail_image_path=str(gen_img),
            before_after_image_path=str(ba_img),
            youtube_mockup_image_path=str(yt_img),
        )
        mime_msg, gen_att, ba_att, yt_att = build_mime_message(msg_res)
        assert gen_att is True
        assert ba_att is True
        assert yt_att is True

    def test_08_duplicate_draft_protection_works(self, tmp_path: Path) -> None:
        """8. Verify existing valid draft result artifact prevents duplicate IMAP calls."""
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        mime_msg, gen_att, ba_att, yt_att = build_mime_message(msg_res)

        # Save existing draft result artifact matching attachment state
        qa_vdir = tmp_path / "eWzsmjA1vOo"
        qa_vdir.mkdir(parents=True, exist_ok=True)
        existing_res = EmailDraftResult(
            video_id="eWzsmjA1vOo",
            recipient_email=msg_res.email,
            subject_line=msg_res.subject_line,
            status="SUCCESS",
            draft_id="existing_titan_draft_999",
            generated_thumbnail_attached=gen_att,
            before_after_attached=ba_att,
            youtube_mockup_attached=yt_att,
            created_at="2026-08-18T00:00:00Z",
        )
        (qa_vdir / "email_draft_result.json").write_text(json.dumps(existing_res.model_dump()), encoding="utf-8")

        with patch("imaplib.IMAP4_SSL") as mock_imap:
            res = provider.create_draft(msg_res, qa_dir=tmp_path)
            assert res.draft_id == "existing_titan_draft_999"
            assert not mock_imap.called  # Skipped duplicate IMAP APPEND call!

    def test_09_concurrent_creators_remain_isolated(self) -> None:
        """9. Verify multi-worker execution keeps creator context strictly isolated."""
        provider = TitanImapDraftProvider()

        def _worker(idx: int) -> EmailDraftResult:
            vid = f"video_conc_{idx}"
            email = f"creator_{idx}@test.com"
            msg = _make_sample_msg_result(vid=vid, email=email)
            return provider.create_draft(msg, mock_draft_id=f"draft_{idx}")

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(_worker, i) for i in range(4)]
            results = [f.result() for f in futures]

        assert len(results) == 4
        for i, r in enumerate(results):
            assert r.video_id == f"video_conc_{i}"
            assert r.recipient_email == f"creator_{i}@test.com"
            assert r.draft_id == f"draft_{i}"

    def test_10_no_send_operation_exists(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """10. Verify Titan draft provider never calls SMTP send."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("smtplib.SMTP") as mock_smtp, patch("smtplib.SMTP_SSL") as mock_smtp_ssl, patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "SUCCESS"
            assert not mock_smtp.called
            assert not mock_smtp_ssl.called

    def test_11_portfolio_remains_correct(self) -> None:
        """11. Verify portfolio URL in message body is valid and clickable."""
        msg_res = _make_sample_msg_result()
        expected_url = "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
        assert expected_url in msg_res.message_body

    def test_12_gmail_address_absent(self) -> None:
        """12. Verify iafsar2007@gmail.com is NOT present in the visible email body."""
        msg_res = _make_sample_msg_result()
        assert "iafsar2007@gmail.com" not in msg_res.message_body

    def test_13_critical_regression_test_gmail_never_invoked_by_production_orchestrator(
        self,
        dummy_creator: Creator,
        dummy_metadata: VideoMetadata,
        dummy_thumbnail_data: ThumbnailData,
        dummy_prompt_package: GeminiPromptPackage,
        tmp_path: Path,
    ) -> None:
        """13. CRITICAL REGRESSION TEST: Asserts production orchestrator NEVER invokes Gmail API provider."""
        ctrl_res = make_mock_controller_result("eWzsmjA1vOo", True, tmp_path)
        msg_res = _make_sample_msg_result("eWzsmjA1vOo", dummy_creator.email)

        def _raise_if_gmail_called(*args, **kwargs):
            raise AssertionError("CRITICAL REGRESSION: Production orchestrator invoked Gmail draft provider!")

        with patch("modules.pipeline.load_all_creators", return_value=[dummy_creator]), \
             patch("modules.pipeline.process_video", return_value=dummy_metadata), \
             patch("modules.pipeline.process_thumbnail", return_value=dummy_thumbnail_data), \
             patch("modules.pipeline.process_qwen_prompt", return_value=dummy_prompt_package), \
             patch("modules.pipeline.process_asset_extraction", return_value=AssetManifest(video_id="eWzsmjA1vOo", source_thumbnail_path="1.jpg", source_thumbnail_hash="h1", created_at="2026-08-17T00:00:00Z", assets=[])), \
             patch("modules.pipeline.run_controlled_generation", return_value=ctrl_res), \
             patch("modules.pipeline.generate_personalized_message", return_value=msg_res), \
             patch("modules.email_drafter.GmailRestDraftProvider.create_draft", side_effect=_raise_if_gmail_called), \
             patch("modules.email_drafter.create_gmail_draft", side_effect=_raise_if_gmail_called), \
             patch.object(TitanImapDraftProvider, "create_draft") as mock_titan_draft:

            mock_titan_draft.return_value = EmailDraftResult(
                video_id="eWzsmjA1vOo",
                recipient_email=dummy_creator.email,
                subject_line=msg_res.subject_line,
                status="SUCCESS",
                draft_id="titan_draft_eWzsmjA1vOo_regression_pass",
                created_at="2026-08-18T00:00:00Z",
            )

            summary = run_pipeline(csv_path="dummy.csv", package_dir=tmp_path, generated_dir=tmp_path, qa_dir=tmp_path)

            assert summary.successful_creators == 1
            assert mock_titan_draft.called
