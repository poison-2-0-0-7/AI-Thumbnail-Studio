"""
test_titan_draft_provider.py
=============================

Comprehensive Pytest suite for Phase N.10.8 Titan IMAP Draft Provider.

Coverage Targets (30 distinct requirements):
1. Titan provider configuration
2. Titan authentication
3. Drafts folder selection
4. MIME preservation
5. IMAP APPEND
6. \Draft flag
7. Sender
8. Recipient
9. Subject
10. HTML body
11. Plain-text body
12. Portfolio URL
13. Generated thumbnail attachment
14. Before/After attachment
15. YouTube homepage attachment
16. Attachment order
17. Original thumbnail never substituted
18. Authentication failure
19. Connection failure
20. APPEND failure
21. Clean logout
22. Concurrent draft creation
23. Provider selection
24. Gmail provider still works
25. Titan provider does not call SMTP
26. Titan provider does not call Gmail
27. Titan password never appears in logs
28. Cached artifact paths remain correct
29. Recipient isolation
30. Video_id isolation

All tests run fully offline with mocked IMAP / HTTP calls.
"""

from __future__ import annotations

import concurrent.futures
import imaplib
import json
from pathlib import Path
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from modules.config import (
    EMAIL_PROVIDER,
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
)
from modules.email_drafter import (
    EmailDraftProvider,
    GmailRestDraftProvider,
    TitanImapDraftProvider,
    build_mime_message,
    create_email_draft,
    create_gmail_draft,
    get_draft_provider,
)
from modules.models import (
    EmailDraftInput,
    EmailDraftResult,
    PersonalizedMessageResult,
)

VALID_VIDEO_ID = "eWzsmjA1vOo"
VALID_EMAIL = "spurthiravi9199@gmail.com"


def _make_sample_msg_result(**overrides: Any) -> PersonalizedMessageResult:
    """Helper to construct a valid PersonalizedMessageResult."""
    base = {
        "video_id": VALID_VIDEO_ID,
        "email": VALID_EMAIL,
        "uploader": "Spurthi Vlogs",
        "video_title": "Grocery Shopping Bill Shock in Nepal",
        "status": "SUCCESS",
        "subject_line": "Grocery bill shock — thumbnail idea",
        "message_body": "Hi Spurthi,\n\nYour supermarket checkout moment with Mummy's reaction was easily the standout highlight of the Nepal grocery vlog.\n\nIn the current thumbnail, that genuine bill shock expression and the grocery receipt details are scaled down, making it hard to parse on phone feeds.\n\nI built a redesign bringing Mummy's shocked reaction to the foreground alongside a clean 'BILL SHOCK' visual callout. I've attached the redesigned thumbnail, a side-by-side Before/After comparison, and a YouTube homepage preview.\n\nWould you be open to testing this direction on one of your next uploads?\n\nBest,\nAfsar\nAI Thumbnail Studio\nPortfolio: https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1",
        "personalization_signals_used": ["creator_name", "video_title"],
        "generated_thumbnail_image_path": None,
        "original_thumbnail_image_path": None,
        "before_after_image_path": None,
        "youtube_mockup_image_path": None,
        "created_at": "2026-08-18T00:00:00Z",
    }
    base.update(overrides)
    return PersonalizedMessageResult(**base)


class TestTitanDraftProviderModule:
    """Comprehensive unit test suite for Phase N.10.8 Titan IMAP Draft Provider."""

    def test_01_titan_provider_configuration(self) -> None:
        """1. Verify default configuration for Titan provider."""
        provider = TitanImapDraftProvider()
        assert provider.titan_email == TITAN_EMAIL
        assert provider.imap_host == TITAN_IMAP_HOST
        assert provider.imap_port == TITAN_IMAP_PORT
        assert provider.drafts_folder == TITAN_DRAFTS_FOLDER

    def test_02_titan_authentication(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """2. Verify IMAP login authentication call with correct parameters."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_test_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)

            assert res.status == "SUCCESS"
            mock_imap.login.assert_called_once_with(TITAN_EMAIL, "secret_test_pass")

    def test_03_drafts_folder_selection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """3. Verify target Drafts folder is selected/appended."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider(drafts_folder="Drafts")

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "SUCCESS"
            assert "Drafts" in mock_imap.append.call_args[0][0]

    def test_04_mime_preservation(self) -> None:
        """4. Verify MIME building is preserved intact."""
        msg_res = _make_sample_msg_result()
        mime_msg, gen_att, ba_att, yt_att = build_mime_message(msg_res)
        assert mime_msg["To"] == VALID_EMAIL
        assert mime_msg["Subject"] == msg_res.subject_line

    def test_05_imap_append(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """5. Verify IMAP APPEND is invoked with raw MIME bytes."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "SUCCESS"
            assert mock_imap.append.called
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert isinstance(raw_bytes, bytes)
            assert len(raw_bytes) > 0

    def test_06_draft_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """6. Verify \\Draft flag is passed in IMAP APPEND."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "SUCCESS"
            flags_arg = mock_imap.append.call_args[0][1]
            assert "\\Draft" in flags_arg

    def test_07_sender(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """7. Verify From: header is set to Titan sender account."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            provider.create_draft(msg_res, force_refresh=True)
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"From: afsar@aithumbnailstudio.in" in raw_bytes

    def test_08_recipient(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """8. Verify To: header matches creator recipient email."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result(email="target_creator@youtube.com")
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.recipient_email == "target_creator@youtube.com"
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"To: target_creator@youtube.com" in raw_bytes

    def test_09_subject(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """9. Verify Subject: header matches personalized message subject."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result(subject_line="Special Redesign Proposal")
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.subject_line == "Special Redesign Proposal"
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"Subject: Special Redesign Proposal" in raw_bytes

    def test_10_html_body(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """10. Verify HTML body formatting is included."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            provider.create_draft(msg_res, force_refresh=True)
            raw_bytes = mock_imap.append.call_args[0][-1]
            from email.parser import BytesParser
            from email.policy import default
            parsed = BytesParser(policy=default).parsebytes(raw_bytes)
            html_content = ""
            for part in parsed.walk():
                if part.get_content_type() == "text/html":
                    html_content = part.get_content()
                    break
            assert "<p>" in html_content
            assert "spurthi" in html_content.lower() or "portfolio" in html_content.lower()

    def test_11_plain_text_body(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """11. Verify plain-text alternative is included."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            provider.create_draft(msg_res, force_refresh=True)
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"text/plain" in raw_bytes

    def test_12_portfolio_url(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """12. Verify Portfolio URL with visible text Portfolio."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            provider.create_draft(msg_res, force_refresh=True)
            raw_bytes = mock_imap.append.call_args[0][-1]
            from email.parser import BytesParser
            from email.policy import default
            parsed = BytesParser(policy=default).parsebytes(raw_bytes)
            html_content = ""
            for part in parsed.walk():
                if part.get_content_type() == "text/html":
                    html_content = part.get_content()
                    break

            portfolio_url = "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
            assert portfolio_url in html_content
            assert ">Portfolio<" in html_content

    def test_13_generated_thumbnail_attachment(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """13. Verify generated redesigned thumbnail is attached."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        gen_img = tmp_path / "gen.png"
        gen_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00fake_gen_image_data")

        msg_res = _make_sample_msg_result(generated_thumbnail_image_path=str(gen_img))
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.generated_thumbnail_attached is True
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"<generated_thumbnail>" in raw_bytes

    def test_14_before_after_attachment(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """14. Verify Before/After comparison image is attached."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        ba_img = tmp_path / "ba.png"
        ba_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00fake_ba_image_data")

        msg_res = _make_sample_msg_result(before_after_image_path=str(ba_img))
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.before_after_attached is True
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"<before_after>" in raw_bytes

    def test_15_youtube_homepage_attachment(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """15. Verify YouTube homepage mockup image is attached."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        yt_img = tmp_path / "yt.png"
        yt_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00fake_yt_image_data")

        msg_res = _make_sample_msg_result(youtube_mockup_image_path=str(yt_img))
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.youtube_mockup_attached is True
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"<youtube_mockup>" in raw_bytes

    def test_16_attachment_order(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """16. Verify attachment order: Redesign, Before/After, YouTube mockup."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        gen_img = tmp_path / "gen.png"
        gen_img.write_bytes(b"GEN")
        ba_img = tmp_path / "ba.png"
        ba_img.write_bytes(b"BA")
        yt_img = tmp_path / "yt.png"
        yt_img.write_bytes(b"YT")

        msg_res = _make_sample_msg_result(
            generated_thumbnail_image_path=str(gen_img),
            before_after_image_path=str(ba_img),
            youtube_mockup_image_path=str(yt_img),
        )
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.generated_thumbnail_attached is True
            assert res.before_after_attached is True
            assert res.youtube_mockup_attached is True

            raw_bytes = mock_imap.append.call_args[0][-1]
            pos_gen = raw_bytes.find(b"<generated_thumbnail>")
            pos_ba = raw_bytes.find(b"<before_after>")
            pos_yt = raw_bytes.find(b"<youtube_mockup>")

            assert pos_gen < pos_ba < pos_yt

    def test_17_original_thumbnail_never_substituted(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """17. Verify original thumbnail is never substituted for generated thumbnail."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        orig_img = tmp_path / "orig.jpg"
        orig_img.write_bytes(b"ORIGINAL_THUMBNAIL_BYTES")

        msg_res = _make_sample_msg_result(
            generated_thumbnail_image_path=None,
            original_thumbnail_image_path=str(orig_img),
        )
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.original_thumbnail_attached is False
            raw_bytes = mock_imap.append.call_args[0][-1]
            assert b"ORIGINAL_THUMBNAIL_BYTES" not in raw_bytes

    def test_18_authentication_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """18. Verify IMAP authentication failure returns status='FAILURE'."""
        monkeypatch.setenv("TITAN_PASSWORD", "invalid_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("NO", [b"Authentication failed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "FAILURE"
            assert res.draft_id is None
            assert "authentication failed" in res.error_message.lower()

    def test_19_connection_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """19. Verify IMAP socket connection failure returns status='FAILURE'."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL", side_effect=OSError("Connection refused")):
            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "FAILURE"
            assert res.draft_id is None
            assert "connection refused" in res.error_message.lower()

    def test_20_append_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """20. Verify IMAP APPEND failure returns status='FAILURE'."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("NO", [b"APPEND failed: Quota exceeded"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "FAILURE"
            assert res.draft_id is None
            assert "append failed" in res.error_message.lower()

    def test_21_clean_logout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """21. Verify IMAP session cleanly logs out in finally block."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            provider.create_draft(msg_res, force_refresh=True)
            mock_imap.logout.assert_called_once()

    def test_22_concurrent_draft_creation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """22. Verify concurrent draft creation in multiple threads is thread-safe."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        provider = TitanImapDraftProvider()

        def _worker(idx: int) -> EmailDraftResult:
            msg_res = _make_sample_msg_result(video_id=f"vid_conc_{idx}")
            with patch("imaplib.IMAP4_SSL") as mock_imap_cls:
                mock_imap = MagicMock()
                mock_imap.login.return_value = ("OK", [b"Logged in"])
                mock_imap.append.return_value = ("OK", [b"APPEND completed"])
                mock_imap_cls.return_value = mock_imap
                return provider.create_draft(msg_res, mock_draft_id=f"draft_conc_{idx}", force_refresh=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(_worker, i) for i in range(4)]
            results = [f.result() for f in futures]

        assert len(results) == 4
        for i, res in enumerate(results):
            assert res.status in ("SUCCESS", "PARTIAL")
            assert res.video_id == f"vid_conc_{i}"

    def test_23_provider_selection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """23. Verify provider selection (titan vs gmail)."""
        monkeypatch.setenv("EMAIL_PROVIDER", "titan")
        prov_titan = get_draft_provider()
        assert isinstance(prov_titan, TitanImapDraftProvider)

        monkeypatch.setenv("EMAIL_PROVIDER", "gmail")
        prov_gmail = get_draft_provider()
        assert isinstance(prov_gmail, GmailRestDraftProvider)

        with pytest.raises(ValueError, match="Unsupported email draft provider"):
            get_draft_provider("unknown_provider")

    def test_24_gmail_provider_still_works(self) -> None:
        """24. Verify Gmail provider still creates drafts via mock mode."""
        msg_res = _make_sample_msg_result()
        res = create_gmail_draft(msg_res, mock_draft_id="gmail_rollback_123")
        assert res.status == "SUCCESS"
        assert res.draft_id == "gmail_rollback_123"

    def test_25_titan_provider_does_not_call_smtp(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """25. Security Assertion: Titan provider NEVER calls SMTP."""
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

    def test_26_titan_provider_does_not_call_gmail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """26. Security Assertion: Titan provider NEVER calls Gmail REST API."""
        monkeypatch.setenv("TITAN_PASSWORD", "secret_pass")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("requests.post") as mock_post, patch("imaplib.IMAP4_SSL") as mock_imap_cls:
            mock_imap = MagicMock()
            mock_imap.login.return_value = ("OK", [b"Logged in"])
            mock_imap.append.return_value = ("OK", [b"APPEND completed"])
            mock_imap_cls.return_value = mock_imap

            res = provider.create_draft(msg_res, force_refresh=True)
            assert res.status == "SUCCESS"
            assert not mock_post.called

    def test_27_titan_password_never_appears_in_logs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """27. Verify TITAN_PASSWORD does not appear in result object or exception messages."""
        monkeypatch.setenv("TITAN_PASSWORD", "super_secret_pass_999")
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()

        with patch("imaplib.IMAP4_SSL", side_effect=RuntimeError("Auth failed for super_secret_pass_999")):
            res = provider.create_draft(msg_res, force_refresh=True)
            res_str = str(res.model_dump())
            assert "super_secret_pass_999" not in res_str

    def test_28_cached_artifact_paths_remain_correct(self, tmp_path: Path) -> None:
        """28. Verify cached draft result artifacts are persisted to qa_dir."""
        msg_res = _make_sample_msg_result()
        provider = TitanImapDraftProvider()
        res = provider.create_draft(msg_res, mock_draft_id="mock_cached_456", qa_dir=tmp_path)

        draft_file = tmp_path / VALID_VIDEO_ID / "email_draft_result.json"
        assert draft_file.exists()
        cached_data = json.loads(draft_file.read_text(encoding="utf-8"))
        assert cached_data["draft_id"] == "mock_cached_456"

    def test_29_recipient_isolation(self) -> None:
        """29. Verify empty recipient email raises ValueError."""
        msg_res = _make_sample_msg_result(email="")
        provider = TitanImapDraftProvider()
        with pytest.raises(ValueError, match="Recipient email address"):
            provider.create_draft(msg_res)

    def test_30_video_id_isolation(self) -> None:
        """30. Verify empty video_id raises ValueError."""
        msg_res = _make_sample_msg_result(video_id="")
        provider = TitanImapDraftProvider()
        with pytest.raises(ValueError, match="video_id"):
            provider.create_draft(msg_res)
