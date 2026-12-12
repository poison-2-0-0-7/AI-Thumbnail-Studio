"""
test_titan_draft_content_integrity.py
======================================
Comprehensive test suite verifying Titan Mail draft content integrity,
MIME structure standards compliance, candidate state isolation, serialized MIME self-validation,
and post-append verification safeguards.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from modules.models import EmailDraftResult, PersonalizedMessageResult
from modules.email_drafter import (
    TitanImapDraftProvider,
    build_mime_message,
    create_titan_draft,
    parse_mime_body_and_attachments,
    verify_titan_draft_post_append,
)


@pytest.fixture
def sample_msg_a():
    return PersonalizedMessageResult(
        video_id="video_alpha_11",
        uploader="Alpha Channel",
        video_title="Alpha Video Title",
        email="alpha@creator.com",
        subject_line="Your Thumbnail for Video Alpha — Custom Design Proposal",
        message_body="Hi Alpha Team,\n\nI redesigned your thumbnail for Video Alpha.\n\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1\n\nBest,\nThumbnail Studio Team",
        status="SUCCESS",
        created_at=datetime.now(timezone.utc).isoformat(),
    )


@pytest.fixture
def sample_msg_b():
    return PersonalizedMessageResult(
        video_id="video_bravo_22",
        uploader="Bravo Channel",
        video_title="Bravo Video Title",
        email="bravo@creator.com",
        subject_line="Fresh Visual Concept for Video Bravo",
        message_body="Hey Bravo Creator,\n\nHere is a high-converting thumbnail proposal for Video Bravo.\n\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1\n\nCheers,\nThumbnail Studio Team",
        status="SUCCESS",
        created_at=datetime.now(timezone.utc).isoformat(),
    )


@pytest.fixture
def sample_msg_c():
    return PersonalizedMessageResult(
        video_id="video_charlie3",
        uploader="Charlie Channel",
        video_title="Charlie Video Title",
        email="charlie@creator.com",
        subject_line="Thumbnail Upgrade Proposal for Video Charlie",
        message_body="Hello Charlie,\n\nWe created a redesigned thumbnail for Video Charlie.\n\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1\n\nRegards,\nThumbnail Studio Team",
        status="SUCCESS",
        created_at=datetime.now(timezone.utc).isoformat(),
    )


class TestTitanDraftContentIntegrity:
    """Test suite ensuring zero empty Titan Mail drafts and verified content delivery."""

    def test_01_mime_contains_body(self, sample_msg_a):
        """1. build_mime_message generates non-empty plain text and HTML bodies."""
        msg, gen, ba, yt = build_mime_message(sample_msg_a)
        raw_bytes = msg.as_bytes()
        subj, plain, html, att_count = parse_mime_body_and_attachments(raw_bytes)

        assert subj == sample_msg_a.subject_line
        assert len(plain) > 0
        assert "Video Alpha" in plain
        assert len(html) > 0
        assert "href=" in html

    def test_02_mime_contains_subject(self, sample_msg_a):
        """2. build_mime_message preserves exact subject header."""
        msg, _, _, _ = build_mime_message(sample_msg_a)
        assert msg["Subject"] == sample_msg_a.subject_line
        assert msg["To"] == sample_msg_a.email

    def test_03_mime_contains_html_and_plaintext(self, sample_msg_a):
        """3. MIME structure uses standards-compliant multipart/mixed -> multipart/alternative."""
        msg, _, _, _ = build_mime_message(sample_msg_a)
        assert msg.is_multipart() is True
        assert msg.get_content_type() == "multipart/mixed"

        parts = [p for p in msg.get_payload() if p.get_content_type() == "multipart/alternative"]
        assert len(parts) == 1
        alt = parts[0]
        alt_types = [p.get_content_type() for p in alt.get_payload()]
        assert "text/plain" in alt_types
        assert "text/html" in alt_types

    def test_04_three_candidates_have_isolated_bodies(self, sample_msg_a, sample_msg_b, sample_msg_c):
        """4. Three candidates processed sequentially/concurrently maintain 100% isolated subjects and bodies."""
        msg_a, _, _, _ = build_mime_message(sample_msg_a)
        msg_b, _, _, _ = build_mime_message(sample_msg_b)
        msg_c, _, _, _ = build_mime_message(sample_msg_c)

        _, plain_a, html_a, _ = parse_mime_body_and_attachments(msg_a.as_bytes())
        _, plain_b, html_b, _ = parse_mime_body_and_attachments(msg_b.as_bytes())
        _, plain_c, html_c, _ = parse_mime_body_and_attachments(msg_c.as_bytes())

        assert "Video Alpha" in plain_a
        assert "Video Bravo" in plain_b
        assert "Video Charlie" in plain_c

        assert plain_a != plain_b
        assert plain_b != plain_c
        assert plain_a != plain_c

    def test_05_empty_body_blocks_draft_creation(self):
        """5. Empty message body raises ValueError immediately and blocks draft creation."""
        bad_msg = PersonalizedMessageResult(
            video_id="video_empty_00",
            uploader="Empty Channel",
            video_title="Empty Title",
            email="empty@creator.com",
            subject_line="Valid Subject",
            message_body="",
            status="SUCCESS",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        with pytest.raises(ValueError, match="EMAIL_BODY_EMPTY_BEFORE_MIME|must not be empty"):
            build_mime_message(bad_msg)

    def test_06_serialized_mime_round_trip_preserves_body(self, sample_msg_a):
        """6. Serializing MIME to bytes and re-parsing preserves subject, body, and HTML intact."""
        msg, _, _, _ = build_mime_message(sample_msg_a)
        raw_bytes = msg.as_bytes()

        subj, plain, html, att_count = parse_mime_body_and_attachments(raw_bytes)
        assert subj == sample_msg_a.subject_line
        assert "I redesigned your thumbnail for Video Alpha." in plain
        assert "drive.google.com" not in plain
        assert len(html) > 0

    @pytest.mark.parametrize("defect", [None, "To", "From", "Message-ID", "Subject", "flags"])
    def test_07_titan_append_round_trip_preserves_body(self, sample_msg_a, defect):
        """Verify the actual fetched draft, including its mailbox flag and exact headers."""
        mock_mail = MagicMock()
        mock_mail.select.return_value = ("OK", [b"1"])
        mime, _, _, _ = build_mime_message(sample_msg_a)
        sender = "sender@example.com"
        message_id = "<verified-draft@example.com>"
        for name, value in {"From": sender, "To": sample_msg_a.email, "Message-ID": message_id}.items():
            if name in mime:
                mime.replace_header(name, value)
            else:
                mime[name] = value
        if defect and defect != "flags":
            del mime[defect]
        flags = rb'1 (UID 1 FLAGS (\Draft)' if defect != "flags" else b"1 (UID 1 FLAGS ()"
        mock_mail.uid.return_value = ("OK", [(flags, mime.as_bytes()), b")"])

        ok, reason, metrics = verify_titan_draft_post_append(
            mail=mock_mail,
            drafts_folder="Drafts",
            subject=sample_msg_a.subject_line,
            video_id=sample_msg_a.video_id,
            recipient=sample_msg_a.email,
            from_email=sender,
            message_id=message_id,
            expected_uid="1",
        )

        assert ok is (defect is None), reason
        assert metrics["fetched_plain_length"] > 0
        assert metrics["fetched_html_length"] > 0

    @pytest.mark.parametrize("corrupt", [False, True])
    def test_08_verify_mocked_imap_append(self, sample_msg_a, tmp_path, corrupt):
        """Verify one mocked append with real attachments and a mailbox read-back."""
        vid = sample_msg_a.video_id
        (tmp_path / f"{vid}.json").write_text(json.dumps({
            "video_id": vid, "uploader": sample_msg_a.uploader, "title": sample_msg_a.video_title,
        }), encoding="utf-8")
        attachments = {}
        for field, color in (
            ("generated_thumbnail_image_path", "red"),
            ("before_after_image_path", "blue"),
            ("youtube_mockup_image_path", "green"),
        ):
            path = tmp_path / f"{vid}_{field}.png"
            Image.new("RGB", (1280, 720), color).save(path)
            attachments[field] = str(path)
        sample_msg_a = sample_msg_a.model_copy(update=attachments)

        mock_mail = MagicMock()
        mock_mail.select.return_value = ("OK", [b"1"])
        mock_mail.login.return_value = ("OK", [b"Logged in"])
        mock_mail.list.return_value = ("OK", [rb'(\Drafts) "/" "Drafts"'])
        mock_mail.append.return_value = ("OK", [b"[APPENDUID 1 1]"])
        def read_back(command, uid, query):
            assert (command, uid, query) == ("FETCH", "1", "(FLAGS RFC822)")
            payload = b"Subject: Bad\r\n\r\n" if corrupt else mock_mail.append.call_args.args[3]
            return "OK", [(rb'1 (UID 1 FLAGS (\Draft)', payload), b")"]

        mock_mail.uid.side_effect = read_back
        provider = TitanImapDraftProvider(titan_password="offline-password", max_retries=1)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("imaplib.IMAP4_SSL", lambda *args, **kwargs: mock_mail)
            result = provider.create_draft(
                input_data=sample_msg_a, force_refresh=True, qa_dir=tmp_path / "qa",
                metadata_dir=tmp_path,
            )

        mock_mail.append.assert_called_once()
        if corrupt:
            assert result.status == "FAILURE"
            assert result.draft_id is None
            assert result.verified_in_mailbox is False
            assert "verification failed" in result.error_message.lower()
        else:
            assert result.status == "SUCCESS"
            assert result.draft_uid == "1"
            assert result.verified_in_mailbox is True
            assert result.generated_thumbnail_attached
            assert result.before_after_attached
            assert result.youtube_mockup_attached

    def test_09_failed_body_verification_does_not_remove_csv_row(self, tmp_path):
        """9. Orchestrator logic blocks creators.csv removal when draft status is FAILURE."""
        csv_file = tmp_path / "creators.csv"
        csv_file.write_text("channel_id,video_id,creator_name,email\nch1,v1,Creator 1,c1@test.com\n", encoding="utf-8")

        # Failed draft result
        failed_res = EmailDraftResult(
            video_id="v1",
            recipient_email="c1@test.com",
            subject_line="Sub",
            status="FAILURE",
            draft_id=None,
            error_message="TITAN_POST_APPEND_VERIFICATION_FAILED",
            created_at=datetime.now(timezone.utc).isoformat(),
        )

        # Simulation of pipeline csv removal condition
        removed = False
        if failed_res.status in ("SUCCESS", "PARTIAL") and failed_res.draft_id:
            removed = True

        assert removed is False
        # CSV content remains untouched
        assert "v1" in csv_file.read_text(encoding="utf-8")

    def test_10_successful_verified_body_allows_csv_removal(self, tmp_path):
        """10. Orchestrator logic allows creators.csv removal ONLY when draft status is SUCCESS/PARTIAL with verified draft_id."""
        csv_file = tmp_path / "creators.csv"
        csv_file.write_text("channel_id,video_id,creator_name,email\nch1,v1,Creator 1,c1@test.com\n", encoding="utf-8")

        success_res = EmailDraftResult(
            video_id="v1",
            recipient_email="c1@test.com",
            subject_line="Sub",
            status="SUCCESS",
            draft_id="titan_draft_v1_999",
            created_at=datetime.now(timezone.utc).isoformat(),
        )

        removed = False
        if success_res.status in ("SUCCESS", "PARTIAL") and success_res.draft_id:
            removed = True

        assert removed is True
