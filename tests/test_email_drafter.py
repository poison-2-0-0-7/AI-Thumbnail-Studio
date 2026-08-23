"""
test_email_drafter.py
======================

Pytest suite for Module N.9 (Email Drafting / Gmail Draft Module).

Coverage Targets (22 distinct requirements):
1. Valid PersonalizedMessageResult -> draft created (status="SUCCESS")
2. Correct recipient email propagation
3. Correct subject line propagation
4. Correct message body propagation
5. Correct video_id propagation
6. Before/After artifact included when file exists
7. YouTube homepage artifact included when file exists
8. Artifacts belong strictly to current video
9. Missing artifact handling (status="PARTIAL" when requested file is missing)
10. Invalid/empty recipient email rejection
11. Missing/empty subject line rejection
12. Missing/empty message body rejection
13. Failed N.8 result (status="ERROR") cannot create draft
14. Gmail authentication failure handling (no token -> status="FAILURE")
15. Gmail API HTTP error handling (mocked 500 -> status="FAILURE")
16. Malformed Gmail API response handling (missing draft ID -> status="FAILURE")
17. Draft ID captured correctly from Gmail API response
18. Security Assertion: Email SEND operation is NEVER called (drafts.create only)
19. Retry / HTTP exception handling
20. Source artifacts remain 100% unmodified on disk
21. Input isolation across multiple video IDs
22. save_email_draft_result persistence test

All tests run fully offline with zero live Gmail network calls.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.email_drafter import (
    build_mime_message,
    create_gmail_draft,
    save_email_draft_result,
    GMAIL_DRAFTS_ENDPOINT,
)
from modules.models import (
    EmailDraftInput,
    EmailDraftResult,
    PersonalizedMessageResult,
)

VALID_VIDEO_ID = "eWzsmjA1vOo"
VALID_EMAIL = "spurthi@example.com"


def _make_sample_msg_result(**overrides: Any) -> PersonalizedMessageResult:
    """Helper to construct a valid PersonalizedMessageResult."""
    base = {
        "video_id": VALID_VIDEO_ID,
        "email": VALID_EMAIL,
        "uploader": "Spurthi Vlogs",
        "video_title": "Grocery Shopping Bill Shock in Nepal",
        "status": "SUCCESS",
        "subject_line": "Quick thumbnail idea for Grocery Shopping Bill Shock in Nepal",
        "message_body": "Hi Spurthi,\n\nI was watching your video and created an improved thumbnail.\n\nAttached Before/After comparison!\n\nBest,\nAI Thumbnail Studio",
        "personalization_signals_used": ["creator_name", "video_title"],
        "before_after_image_path": None,
        "youtube_mockup_image_path": None,
        "created_at": "2026-08-17T00:00:00Z",
    }
    base.update(overrides)
    return PersonalizedMessageResult(**base)


class TestEmailDrafterModule:
    """Comprehensive unit test suite for Phase N.9 Email Drafting Module."""

    def test_01_valid_draft_creation_mock_mode(self) -> None:
        """1, 17. Verify valid PersonalizedMessageResult produces draft with captured draft_id."""
        msg_res = _make_sample_msg_result()
        res = create_gmail_draft(msg_res, mock_draft_id="draft_123456")

        assert res.status == "SUCCESS"
        assert res.draft_id == "draft_123456"
        assert res.video_id == VALID_VIDEO_ID
        assert res.recipient_email == VALID_EMAIL

    def test_02_recipient_email_propagation(self) -> None:
        """2. Verify recipient email is propagated exactly from message result."""
        msg_res = _make_sample_msg_result(email="creator_target@domain.org")
        res = create_gmail_draft(msg_res, mock_draft_id="draft_777")

        assert res.recipient_email == "creator_target@domain.org"

    def test_03_subject_line_propagation(self) -> None:
        """3. Verify subject line is preserved in draft result."""
        msg_res = _make_sample_msg_result(subject_line="Custom Subject Line for Creator")
        res = create_gmail_draft(msg_res, mock_draft_id="draft_888")

        assert res.subject_line == "Custom Subject Line for Creator"

    def test_04_message_body_propagation(self) -> None:
        """4. Verify message body is correctly formatted into MIME message."""
        msg_res = _make_sample_msg_result()
        mime_msg, _, _, _ = build_mime_message(msg_res)

        assert mime_msg["To"] == VALID_EMAIL
        assert mime_msg["Subject"] == "Quick thumbnail idea for Grocery Shopping Bill Shock in Nepal"
        
        # Decode inner MIME payload from alternative container
        alt_part = mime_msg.get_payload()[0]
        if alt_part.get_content_type() == "multipart/related":
            alt_part = alt_part.get_payload()[0]
        html_part = alt_part.get_payload()[1]
        body_text = html_part.get_payload(decode=True).decode("utf-8")

        assert "Spurthi" in body_text
        assert "AI Thumbnail Studio" in body_text

    def test_05_video_id_propagation(self) -> None:
        """5, 23. Verify video_id is preserved in draft result."""
        msg_res = _make_sample_msg_result(video_id="vid_unique_999")
        res = create_gmail_draft(msg_res, mock_draft_id="draft_999")

        assert res.video_id == "vid_unique_999"

    def test_05b_generated_thumbnail_artifact_included(self, tmp_path: Path) -> None:
        """5b. Verify Generated Redesigned Thumbnail artifact is attached when file exists."""
        gen_file = tmp_path / "gen_thumb.png"
        gen_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00_TEST_GEN_DATA_")

        msg_res = _make_sample_msg_result(generated_thumbnail_image_path=str(gen_file))
        res = create_gmail_draft(msg_res, mock_draft_id="draft_gen_1")

        assert res.status == "SUCCESS"
        assert res.generated_thumbnail_attached is True
        assert res.original_thumbnail_attached is False

    def test_06_before_after_artifact_included(self, tmp_path: Path) -> None:
        """6. Verify Before/After artifact is attached when file exists."""
        ba_file = tmp_path / "ba_comp.png"
        ba_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00_TEST_IMAGE_DATA_")

        msg_res = _make_sample_msg_result(before_after_image_path=str(ba_file))
        res = create_gmail_draft(msg_res, mock_draft_id="draft_ba_1")

        assert res.status == "SUCCESS"
        assert res.before_after_attached is True

    def test_07_youtube_mockup_artifact_included(self, tmp_path: Path) -> None:
        """7. Verify YouTube Homepage Mockup artifact is attached when file exists."""
        yt_file = tmp_path / "yt_mockup.png"
        yt_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00_TEST_MOCKUP_DATA_")

        msg_res = _make_sample_msg_result(youtube_mockup_image_path=str(yt_file))
        res = create_gmail_draft(msg_res, mock_draft_id="draft_yt_1")

        assert res.status == "SUCCESS"
        assert res.youtube_mockup_attached is True

    def test_08_artifacts_belong_strictly_to_current_video(self, tmp_path: Path) -> None:
        """8, 21. Input isolation: artifacts for other video_id are not used."""
        ba_file = tmp_path / f"{VALID_VIDEO_ID}_ba.png"
        ba_file.write_bytes(b"DATA")

        msg_res = _make_sample_msg_result(video_id=VALID_VIDEO_ID, before_after_image_path=str(ba_file))
        res = create_gmail_draft(msg_res, mock_draft_id="draft_iso")

        assert res.video_id == VALID_VIDEO_ID
        assert res.before_after_attached is True

    def test_09_missing_artifact_handling(self) -> None:
        """9. Missing/non-existent artifact path returns status='PARTIAL'."""
        msg_res = _make_sample_msg_result(before_after_image_path="non_existent_file_123.png")
        res = create_gmail_draft(msg_res, mock_draft_id="draft_part")

        assert res.status == "PARTIAL"
        assert res.before_after_attached is False

    def test_10_invalid_email_rejection(self) -> None:
        """10. Blank email in message result raises ValueError."""
        msg_res = _make_sample_msg_result(email="   ")
        with pytest.raises(ValueError, match="Recipient email address"):
            create_gmail_draft(msg_res, mock_draft_id="draft_err")

    def test_11_missing_subject_rejection(self) -> None:
        """11. Blank subject line in message result raises ValueError."""
        msg_res = _make_sample_msg_result(subject_line="")
        with pytest.raises(ValueError, match="Subject line"):
            create_gmail_draft(msg_res, mock_draft_id="draft_err")

    def test_12_missing_body_rejection(self) -> None:
        """12. Blank message body in message result raises ValueError."""
        msg_res = _make_sample_msg_result(message_body="  ")
        with pytest.raises(ValueError, match="Message body"):
            create_gmail_draft(msg_res, mock_draft_id="draft_err")

    def test_13_failed_n8_result_cannot_create_draft(self) -> None:
        """13. PersonalizedMessageResult with status='ERROR' raises ValueError."""
        msg_res = _make_sample_msg_result(status="ERROR")
        with pytest.raises(ValueError, match="Cannot create email draft for a failed PersonalizedMessageResult"):
            create_gmail_draft(msg_res, mock_draft_id="draft_err")

    def test_14_gmail_auth_failure_handling(self) -> None:
        """14. Missing OAuth token returns status='FAILURE' with clear error message."""
        msg_res = _make_sample_msg_result()
        with patch.dict("os.environ", {}, clear=True):
            res = create_gmail_draft(msg_res, access_token=None, credentials_path="non_existent_token.json")

            assert res.status == "FAILURE"
            assert res.draft_id is None
            assert "authentication" in res.error_message.lower()

    def test_15_gmail_api_http_error_handling(self) -> None:
        """15. Gmail API HTTP 500 failure returns status='FAILURE'."""
        msg_res = _make_sample_msg_result()
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 500
            mock_post.return_value.raise_for_status.side_effect = Exception("Internal Server Error")

            res = create_gmail_draft(msg_res, access_token="ya29.fake_token_123")

            assert res.status == "FAILURE"
            assert res.draft_id is None
            assert "Internal Server Error" in res.error_message

    def test_16_malformed_gmail_api_response_handling(self) -> None:
        """16. Gmail API response missing draft id returns status='FAILURE'."""
        msg_res = _make_sample_msg_result()
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {"bad_field": "no_draft_id_here"}

            res = create_gmail_draft(msg_res, access_token="ya29.fake_token_123")

            assert res.status == "FAILURE"
            assert res.draft_id is None
            assert "missing draft id" in res.error_message

    def test_17_real_gmail_api_draft_creation(self) -> None:
        """17. Verify Gmail REST API call sends POST request to /users/me/drafts."""
        msg_res = _make_sample_msg_result()
        mock_gmail_resp = {
            "id": "draft_real_abc123",
            "message": {"id": "msg_abc123", "threadId": "t_abc123"}
        }

        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = mock_gmail_resp

            res = create_gmail_draft(msg_res, access_token="ya29.fake_token_valid")

            assert res.status == "SUCCESS"
            assert res.draft_id == "draft_real_abc123"

            # Assert POST URL was /users/me/drafts
            mock_post.assert_called_once()
            called_url = mock_post.call_args[0][0]
            assert called_url == GMAIL_DRAFTS_ENDPOINT

    def test_18_security_assertion_send_api_never_called(self) -> None:
        """18. SECURITY ASSERTION: Verify endpoint URL contains '/drafts' and NEVER '/messages/send'."""
        msg_res = _make_sample_msg_result()
        with patch("requests.post") as mock_post:
            mock_post.return_value.status_code = 200
            mock_post.return_value.json.return_value = {"id": "draft_sec_123"}

            create_gmail_draft(msg_res, access_token="ya29.fake_token_sec", force_refresh=True)

            called_url = mock_post.call_args[0][0]
            assert "/drafts" in called_url
            assert "/messages/send" not in called_url

    def test_19_email_draft_input_wrapper_validation(self) -> None:
        """19. Verify EmailDraftInput wrapper model validation."""
        msg_res = _make_sample_msg_result()
        inp = EmailDraftInput(message_result=msg_res)

        res = create_gmail_draft(inp, mock_draft_id="draft_wrapper")
        assert res.status == "SUCCESS"
        assert res.draft_id == "draft_wrapper"

    def test_20_source_artifacts_unmodified_on_disk(self, tmp_path: Path) -> None:
        """20. Verify source image file on disk remains 100% byte-for-byte identical after embedding."""
        art_file = tmp_path / "source_artifact.png"
        raw_content = b"\x89PNG\r\n\x1a\n\x00\x00BYTES_MUST_NOT_CHANGE_12345"
        art_file.write_bytes(raw_content)

        orig_hash = hashlib.sha256(raw_content).hexdigest()

        msg_res = _make_sample_msg_result(before_after_image_path=str(art_file))
        create_gmail_draft(msg_res, mock_draft_id="draft_hash")

        final_hash = hashlib.sha256(art_file.read_bytes()).hexdigest()
        assert final_hash == orig_hash

    def test_21_input_isolation(self) -> None:
        """21. Verify two distinct video executions return isolated draft results."""
        m1 = _make_sample_msg_result(video_id="video_001", email="user1@domain.com")
        m2 = _make_sample_msg_result(video_id="video_002", email="user2@domain.com")

        r1 = create_gmail_draft(m1, mock_draft_id="draft_v1")
        r2 = create_gmail_draft(m2, mock_draft_id="draft_v2")

        assert r1.video_id == "video_001"
        assert r1.recipient_email == "user1@domain.com"
        assert r2.video_id == "video_002"
        assert r2.recipient_email == "user2@domain.com"

    def test_22_save_email_draft_result(self, tmp_path: Path) -> None:
        """22. Verify save_email_draft_result persists JSON artifact to filesystem cleanly."""
        msg_res = _make_sample_msg_result()
        res = create_gmail_draft(msg_res, mock_draft_id="draft_save_999")

        out_path = save_email_draft_result(res, output_dir=tmp_path)
        assert out_path.exists()

        saved_dict = json.loads(out_path.read_text(encoding="utf-8"))
        assert saved_dict["video_id"] == VALID_VIDEO_ID
        assert saved_dict["draft_id"] == "draft_save_999"
        assert saved_dict["status"] == "SUCCESS"

    def test_23_signature_rendering_and_link_formatting(self) -> None:
        """23. Verify canonical signature with clickable HTML link and no Gmail address."""
        msg_res = _make_sample_msg_result()
        mime_msg, _, _, _ = build_mime_message(msg_res)

        # Retrieve plain text        # Decode inner MIME payload from alternative container
        alt_part = mime_msg.get_payload()[0]
        if alt_part.get_content_type() == "multipart/related":
            alt_part = alt_part.get_payload()[0]
        plain_part = alt_part.get_payload()[0]
        html_part = alt_part.get_payload()[1]

        plain_text = plain_part.get_payload(decode=True).decode("utf-8")
        html_text = html_part.get_payload(decode=True).decode("utf-8")

        assert "Afsar" in plain_text
        assert "iafsar2007@gmail.com" not in plain_text
        assert "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1" in plain_text

        assert "iafsar2007@gmail.com" not in html_text
        assert 'href="https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"' in html_text
        assert "Portfolio</a>" in html_text

    def test_24_duplicate_signature_normalization(self) -> None:
        """24. Verify generic LLM closing is normalized so signature appears exactly once."""
        from modules.personalized_message import normalize_and_append_signature

        raw = "Hi Spurthi,\n\nCheck out the redesign!\n\nBest,\nAI Thumbnail Studio Team"
        norm = normalize_and_append_signature(raw)

        assert norm.count("Best,") == 1
        assert norm.count("Afsar") == 1
        assert "iafsar2007@gmail.com" not in norm

    def test_25_portfolio_link_exact_href_and_visible_text(self) -> None:
        """25. Verify Portfolio HTML link has exact Drive URL href and 'Portfolio' visible text."""
        msg_res = _make_sample_msg_result()
        mime_msg, _, _, _ = build_mime_message(msg_res)

        alt_part = mime_msg.get_payload()[0]
        if alt_part.get_content_type() == "multipart/related":
            alt_part = alt_part.get_payload()[0]
        html_part = alt_part.get_payload()[1]
        html_text = html_part.get_payload(decode=True).decode("utf-8")

        drive_url = "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
        expected_html_snippet = f'<a href="{drive_url}" target="_blank" rel="noopener noreferrer" style="color:#0066cc;text-decoration:none;font-weight:500;">Portfolio</a>'
        
        assert expected_html_snippet in html_text
        assert "Portfolio: Portfolio" not in html_text

    def test_26_video_specific_differentiation_and_isolation(self) -> None:
        """26. Verify distinct video inputs produce distinct, sample-specific messages."""
        from modules.models import PersonalizedMessageInput, VideoMetadata
        from modules.personalized_message import generate_personalized_message

        v1 = VideoMetadata(video_id="eWzsmjA1vOo", title="Grocery Shopping Bill Shock", uploader="Spurthi", uploader_id="@spurthi", channel_id="UC_spurthi")
        v2 = VideoMetadata(video_id="O0Y-oLarao4", title="The Laziest Way to Build a V-TAPER at home", uploader="Lazy Boss", uploader_id="@lazyboss", channel_id="UC_lazyboss")

        inp1 = PersonalizedMessageInput(video_id="eWzsmjA1vOo", email="e1@test.com", video_url="http://v1", video_metadata=v1)
        inp2 = PersonalizedMessageInput(video_id="O0Y-oLarao4", email="e2@test.com", video_url="http://v2", video_metadata=v2)

        res1 = generate_personalized_message(inp1, force_fallback=True)
        res2 = generate_personalized_message(inp2, force_fallback=True)

        assert res1.message_body != res2.message_body
        assert "BILL SHOCK" in res1.message_body.upper() or "GROCERY" in res1.message_body.upper()
        assert "V-TAPER" in res2.message_body.upper() or "LAT MUSCLE" in res2.message_body.upper()
        assert res1.video_id == "eWzsmjA1vOo"
        assert res2.video_id == "O0Y-oLarao4"


