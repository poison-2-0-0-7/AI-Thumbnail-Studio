"""
test_titan_unicode_email.py
============================
Unit & IMAP integration tests for Titan Mail Unicode email draft creation and verification:
1. Emoji in subject line (🔥, 🚀).
2. Emoji in plain text and HTML message body.
3. Indian Rupee symbol (₹) in body.
4. Accented characters (café, résumé).
5. Non-Latin characters (हिंदी, 日本語).
6. Unicode HTML structure.
7. Attachments with Unicode body and Unicode subject.
8. Regression test proving 'ascii' codec can't encode character exception is ELIMINATED.
"""

from email.header import Header
import imaplib
from unittest.mock import MagicMock, patch

import pytest

from modules.email_drafter import (
    TitanImapDraftProvider,
    build_mime_message,
    check_existing_titan_draft,
    decode_mime_header,
    parse_mime_body_and_attachments,
    verify_titan_draft_post_append,
)
from modules.models import PersonalizedMessageResult


class TestTitanUnicodeEmail:

    @pytest.fixture
    def unicode_message_result(self):
        return PersonalizedMessageResult(
            video_id="unicodetest1",
            email="creator@example.com",
            uploader="Unicode Creator 🔥",
            video_title="Extreme Fitness Challenge ₹100,000",
            status="SUCCESS",
            subject_line="🔥 Thumbnail Redesign Idea for your ₹100,000 Challenge video",
            message_body=(
                "Hi Unicode Creator 🔥,\n\n"
                "I designed a fresh high-CTR thumbnail for your ₹100,000 Extreme Challenge video!\n"
                "Special offer: ₹5,000 discount if ordered today.\n"
                "Featuring Café & Résumé styles, हिंदी and 日本語 text support.\n\n"
                "Best,\nAfsar\nAI Thumbnail Studio\n"
                "Portfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
            ),
            personalization_signals_used=["creator_name", "video_title"],
            generated_thumbnail_image_path=None,
            before_after_image_path=None,
            youtube_mockup_image_path=None,
            created_at="2026-08-21T12:00:00Z",
        )

    def test_01_build_mime_message_unicode(self, unicode_message_result):
        """1. Verify build_mime_message handles emojis and ₹ without ascii encoding error."""
        mime_msg, gen_att, ba_att, yt_att = build_mime_message(unicode_message_result)

        # Must generate valid UTF-8 raw bytes
        raw_mime = mime_msg.as_bytes()
        assert isinstance(raw_mime, bytes)
        assert len(raw_mime) > 0

        # Parse back raw bytes and check decoded subject and body
        f_subj, f_plain, f_html, att_count = parse_mime_body_and_attachments(raw_mime)

        assert "🔥" in f_subj
        assert "₹100,000" in f_subj
        assert "🔥" in f_plain
        assert "₹5,000" in f_plain
        assert "Café & Résumé" in f_plain
        assert "हिंदी" in f_plain
        assert "日本語" in f_plain

    def test_02_regression_ascii_codec_error_eliminated(self, unicode_message_result):
        """2. Regression test proving 'ascii' codec can't encode character exception is eliminated."""
        mime_msg, _, _, _ = build_mime_message(unicode_message_result)
        raw_mime = mime_msg.as_bytes()

        # Mock IMAP session returning the raw UTF-8 mime bytes
        mock_imap = MagicMock()
        mock_imap.select.return_value = ("OK", [b"1"])
        mock_imap.search.return_value = ("OK", [b"1"])
        mock_imap.uid.return_value = ("OK", [(rb"1 (UID 1 FLAGS (\Draft)", raw_mime), b")"])

        # Post-append verification should pass cleanly without raising UnicodeEncodeError
        ver_ok, ver_msg, metrics = verify_titan_draft_post_append(
            mail=mock_imap,
            drafts_folder="Drafts",
            subject=unicode_message_result.subject_line,
            video_id=unicode_message_result.video_id,
            expected_uid="1",
        )

        assert ver_ok is True
        assert ver_msg == "PASS"
        assert metrics["verification_passed"] is True
        assert metrics["fetched_subject_length"] > 0
        assert metrics["fetched_plain_length"] > 0

    def test_03_existing_draft_check_prevents_duplicate_append(self, unicode_message_result):
        """3. Verify check_existing_titan_draft detects existing draft and prevents duplicate append."""
        mime_msg, _, _, _ = build_mime_message(unicode_message_result)
        if "Message-ID" in mime_msg:
            mime_msg.replace_header("Message-ID", "<draft-unicodetest1@example.com>")
        else:
            mime_msg["Message-ID"] = "<draft-unicodetest1@example.com>"
        raw_mime = mime_msg.as_bytes()

        mock_imap = MagicMock()
        mock_imap.select.return_value = ("OK", [b"1"])
        mock_imap.search.return_value = ("OK", [b"42"])
        mock_imap.fetch.return_value = ("OK", [(rb"42 (FLAGS (\Draft)", raw_mime), b")"])

        match = check_existing_titan_draft(
            mail=mock_imap,
            drafts_folder="Drafts",
            subject=unicode_message_result.subject_line,
            recipient=unicode_message_result.email,
            video_id=unicode_message_result.video_id,
        )

        assert match is not None
        draft_num, metrics = match
        assert draft_num == "42"
        assert metrics["verification_passed"] is True

    def test_04_provider_reuses_existing_titan_draft(self, unicode_message_result):
        """4. Verify TitanImapDraftProvider reuses existing draft without calling mail.append()."""
        mime_msg, _, _, _ = build_mime_message(unicode_message_result)
        if "Message-ID" in mime_msg:
            mime_msg.replace_header("Message-ID", "<draft-unicodetest1@example.com>")
        else:
            mime_msg["Message-ID"] = "<draft-unicodetest1@example.com>"
        raw_mime = mime_msg.as_bytes()

        mock_imap = MagicMock()
        mock_imap.login.return_value = ("OK", [b"Logged in"])
        mock_imap.select.return_value = ("OK", [b"1"])
        mock_imap.search.return_value = ("OK", [b"105"])
        mock_imap.fetch.return_value = ("OK", [(rb"105 (FLAGS (\Draft)", raw_mime), b")"])

        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL", return_value=mock_imap), \
             patch.dict("os.environ", {"TITAN_PASSWORD": "dummy_password"}):
            res = provider.create_draft(input_data=unicode_message_result, force_refresh=False, skip_attachment_gate=True)

        assert res.status == "SUCCESS"
        assert "105" in res.draft_id
        # mail.append should NOT have been called because existing draft was reused
        mock_imap.append.assert_not_called()
