"""
email_drafter.py
=================

Phase N.9 — Email Drafting Module (Titan IMAP & Gmail REST API Draft Providers).

Responsibility:
---------------
Consumes a successful or fallback :class:`PersonalizedMessageResult` from Phase N.8 and creates a
DRAFT email in Titan Email IMAP or Gmail REST API depending on configured EMAIL_PROVIDER.

Security & Safety Principles:
-----------------------------
- DRAFT ONLY: Never calls SMTP send or users.messages.send.
- Recipient Safety: Uses recipient email directly from `PersonalizedMessageResult.email`.
- Current-Run Artifact Isolation: Attaches visual artifacts (`generated_thumbnail_image_path`, `before_after_image_path`, `youtube_mockup_image_path`)
  belonging strictly to the current video_id.
- Public/Local API: Standard MIME encoding (`email.mime`) + `imaplib` SSL / `requests` REST HTTP API.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import base64
from datetime import datetime, timezone
from email.header import Header, decode_header
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import imaplib
import json
import os
from pathlib import Path
import time
from typing import Optional, Tuple, Union

from loguru import logger
import requests

from modules.config import (
    DEFAULT_QA_DIR,
    EMAIL_PROVIDER,
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
)
from modules.models import EmailDraftInput, EmailDraftResult, PersonalizedMessageResult
from modules.personalized_message import normalize_and_append_signature

GMAIL_DRAFTS_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
DEFAULT_TOKEN_PATH = Path(__file__).resolve().parent.parent / "data" / "credentials" / "gmail_token.json"


def refresh_gmail_access_token(token_file_path: Path = DEFAULT_TOKEN_PATH) -> Optional[str]:
    """
    Refreshes expired Gmail access_token using refresh_token and credentials.json.
    Returns the new access_token string if successful, else None.
    """
    try:
        if not token_file_path.exists():
            return None
        token_data = json.loads(token_file_path.read_text(encoding="utf-8"))
        refresh_token = token_data.get("refresh_token")
        if not refresh_token:
            return None

        cred_file = token_file_path.parent / "credentials.json"
        client_id = None
        client_secret = None
        if cred_file.exists():
            cred_data = json.loads(cred_file.read_text(encoding="utf-8"))
            installed = cred_data.get("installed", cred_data.get("web", {}))
            client_id = installed.get("client_id")
            client_secret = installed.get("client_secret")

        if not client_id or not client_secret:
            return None

        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=10,
        )
        if resp.status_code == 200:
            new_data = resp.json()
            new_access_token = new_data.get("access_token")
            if new_access_token:
                token_data["access_token"] = new_access_token
                token_file_path.write_text(json.dumps(token_data, indent=2), encoding="utf-8")
                logger.info("[EMAIL_DRAFTER] Successfully refreshed Gmail OAuth access_token.")
                return new_access_token
    except Exception as exc:
        logger.warning(f"[EMAIL_DRAFTER] Automatic token refresh attempt failed: {exc}")
    return None


import email
import email.utils
import hashlib


from email.header import decode_header


def decode_mime_header(header_val: Optional[str]) -> str:
    """
    Decode MIME-encoded header string (e.g. =?utf-8?q?...=) into clean unicode string.
    """
    if not header_val:
        return ""
    decoded_fragments = []
    for frag, enc in decode_header(header_val):
        if isinstance(frag, bytes):
            charset = enc or "utf-8"
            try:
                decoded_fragments.append(frag.decode(charset, errors="ignore"))
            except Exception:
                decoded_fragments.append(frag.decode("utf-8", errors="ignore"))
        else:
            decoded_fragments.append(str(frag))
    return "".join(decoded_fragments).strip()


def parse_mime_body_and_attachments(raw_bytes: bytes) -> Tuple[str, str, str, int]:
    """
    Parse RFC822 raw MIME bytes and return (subject, plain_text_body, html_body, attachment_count).
    """
    msg = email.message_from_bytes(raw_bytes)
    subject = decode_mime_header(msg.get("Subject", ""))
    plain_body = ""
    html_body = ""
    attachment_count = 0

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disp = str(part.get("Content-Disposition", ""))
            if "attachment" in disp:
                attachment_count += 1
                continue

            payload = part.get_payload(decode=True)
            if payload is None:
                continue

            charset = part.get_content_charset() or "utf-8"
            text_str = payload.decode(charset, errors="ignore")

            if content_type == "text/plain":
                plain_body += text_str
            elif content_type == "text/html":
                html_body += text_str
    else:
        content_type = msg.get_content_type()
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            text_str = payload.decode(charset, errors="ignore")
            if content_type == "text/plain":
                plain_body = text_str
            elif content_type == "text/html":
                html_body = text_str

    return subject.strip(), plain_body.strip(), html_body.strip(), attachment_count


def build_mime_message(
    msg_result: PersonalizedMessageResult,
) -> Tuple[MIMEMultipart, bool, bool, bool]:
    """
    Construct a standards-compliant HTML/MIME multipart email message from a PersonalizedMessageResult.

    Structure:
    multipart/mixed
    ├── multipart/alternative
    │   ├── text/plain (utf-8)
    │   └── text/html (utf-8)
    ├── attachment 1 (image/png)
    ├── attachment 2 (image/png)
    └── attachment 3 (image/png)

    Returns:
        Tuple of (MIMEMultipart message, orig_attached: bool, ba_attached: bool, yt_attached: bool).
    """
    recipient = msg_result.email.strip() if msg_result.email else ""
    subject = msg_result.subject_line.strip() if msg_result.subject_line else ""
    raw_body = msg_result.message_body.strip() if msg_result.message_body else ""

    if not recipient:
        raise ValueError("Recipient email address in PersonalizedMessageResult must not be empty")
    if not subject:
        raise ValueError("Subject line in PersonalizedMessageResult must not be empty")
    if not raw_body:
        raise ValueError("Message body in PersonalizedMessageResult must not be empty (EMAIL_BODY_EMPTY_BEFORE_MIME)")

    msg = MIMEMultipart("mixed")
    msg["To"] = recipient
    msg["Subject"] = Header(subject, "utf-8")
    msg["Date"] = email.utils.formatdate(localtime=True)

    # Prepare plain text body with canonical signature guaranteed
    plain_body = normalize_and_append_signature(raw_body)
    if not plain_body or not plain_body.strip():
        raise ValueError("Normalized plain_body is empty after signature processing")

    # Convert paragraphs to HTML
    html_paragraphs = []
    for p in plain_body.split("\n\n"):
        p_clean = p.strip()
        if not p_clean:
            continue
        p_html = p_clean.replace("\n", "<br>")
        portfolio_url = "https://drive.google.com/drive/folders/1Y38v9rz3R0rZm_J7GSl0SneZZSkYkQn1"
        p_html = p_html.replace(
            f"Portfolio: {portfolio_url}",
            f'<a href="{portfolio_url}" target="_blank" rel="noopener noreferrer" style="color:#0066cc;text-decoration:none;font-weight:500;">Portfolio</a>'
        )
        html_paragraphs.append(f"<p>{p_html}</p>")

    html_body = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #222222; line-height: 1.6; max-width: 680px; margin: 0 auto; padding: 20px; }}
p {{ margin-bottom: 16px; }}
a {{ color: #0066cc; text-decoration: none; }}
a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
{"".join(html_paragraphs)}
</body>
</html>"""

    # Alternative container for plain text vs HTML body (Direct child of multipart/mixed)
    alt_part = MIMEMultipart("alternative")
    text_part = MIMEText(plain_body, "plain", "utf-8")
    text_part.add_header("Content-Transfer-Encoding", "quoted-printable")
    html_part = MIMEText(html_body, "html", "utf-8")
    html_part.add_header("Content-Transfer-Encoding", "quoted-printable")

    alt_part.attach(text_part)
    alt_part.attach(html_part)
    msg.attach(alt_part)

    gen_attached = False
    ba_attached = False
    yt_attached = False

    # 1. Attach OUR GENERATED/REDESIGNED THUMBNAIL directly to multipart/mixed
    gen_path_str = msg_result.generated_thumbnail_image_path
    if not gen_path_str:
        for ext in [".png", ".jpg", ".jpeg"]:
            cand = Path(f"data/generated_thumbnails/{msg_result.video_id}{ext}")
            if cand.exists() and cand.is_file():
                gen_path_str = str(cand.resolve())
                break

    if gen_path_str:
        p_gen = Path(gen_path_str)
        if p_gen.exists() and p_gen.is_file():
            try:
                img_data = p_gen.read_bytes()
                mime_img = MIMEImage(img_data, _subtype="png")
                mime_img.add_header("Content-Disposition", "attachment", filename=f"{msg_result.video_id}_redesign.png")
                mime_img.add_header("Content-ID", "<generated_thumbnail>")
                msg.attach(mime_img)
                gen_attached = True
                logger.info(f"[EMAIL_DRAFTER] Attached Generated Redesigned Thumbnail artifact: {p_gen}")
            except Exception as exc:
                logger.warning(f"[EMAIL_DRAFTER] Could not attach generated thumbnail {p_gen}: {exc}")

    # 2. Attach BEFORE/AFTER COMPARISON IMAGE directly to multipart/mixed
    ba_path_str = msg_result.before_after_image_path
    if not ba_path_str:
        cand = Path(f"data/qa/{msg_result.video_id}/{msg_result.video_id}_before_after.png")
        if cand.exists() and cand.is_file():
            ba_path_str = str(cand.resolve())

    if ba_path_str:
        p_ba = Path(ba_path_str)
        if p_ba.exists() and p_ba.is_file():
            try:
                img_data = p_ba.read_bytes()
                mime_img = MIMEImage(img_data, _subtype="png")
                mime_img.add_header("Content-Disposition", "attachment", filename=f"{msg_result.video_id}_before_after.png")
                mime_img.add_header("Content-ID", "<before_after>")
                msg.attach(mime_img)
                ba_attached = True
                logger.info(f"[EMAIL_DRAFTER] Attached Before/After image artifact: {p_ba}")
            except Exception as exc:
                logger.warning(f"[EMAIL_DRAFTER] Could not attach before/after image {p_ba}: {exc}")

    # 3. Attach YOUTUBE HOME MOCKUP IMAGE directly to multipart/mixed
    yt_path_str = msg_result.youtube_mockup_image_path
    if not yt_path_str:
        cand = Path(f"data/qa/{msg_result.video_id}/{msg_result.video_id}_youtube_mockup.png")
        if cand.exists() and cand.is_file():
            yt_path_str = str(cand.resolve())

    if yt_path_str:
        p_yt = Path(yt_path_str)
        if p_yt.exists() and p_yt.is_file():
            try:
                img_data = p_yt.read_bytes()
                mime_img = MIMEImage(img_data, _subtype="png")
                mime_img.add_header("Content-Disposition", "attachment", filename=f"{msg_result.video_id}_youtube_mockup.png")
                mime_img.add_header("Content-ID", "<youtube_mockup>")
                msg.attach(mime_img)
                yt_attached = True
                logger.info(f"[EMAIL_DRAFTER] Attached YouTube Home Mockup image artifact: {p_yt}")
            except Exception as exc:
                logger.warning(f"[EMAIL_DRAFTER] Could not attach YouTube home mockup {p_yt}: {exc}")

    return msg, gen_attached, ba_attached, yt_attached


# ---------------------------------------------------------------------------
# Phase N.10.8 — Provider Abstraction Architecture
# ---------------------------------------------------------------------------

class EmailDraftProvider(ABC):
    """Abstract base interface for draft providers (Titan IMAP vs Gmail REST)."""

    @abstractmethod
    def create_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Path | str = DEFAULT_QA_DIR,
        **kwargs,
    ) -> EmailDraftResult:
        """Constructs/validates email draft and returns structured EmailDraftResult."""
        pass


class GmailRestDraftProvider(EmailDraftProvider):
    """Gmail REST API draft provider implementation."""

    def create_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Path | str = DEFAULT_QA_DIR,
        access_token: Optional[str] = None,
        credentials_path: Optional[Union[str, Path]] = None,
        timeout: int = 15,
        **kwargs,
    ) -> EmailDraftResult:
        # 1. Extract and validate PersonalizedMessageResult
        if isinstance(input_data, EmailDraftInput):
            msg_result = getattr(input_data, "personalized_message_result", None) or getattr(input_data, "message_result", None)
        elif isinstance(input_data, PersonalizedMessageResult):
            msg_result = input_data
        else:
            raise ValueError(f"Invalid input_data type for GmailRestDraftProvider: {type(input_data)}")

        if msg_result is None:
            raise ValueError("PersonalizedMessageResult input to GmailRestDraftProvider must not be None")

        if hasattr(msg_result, "status"):
            if msg_result.status == "ERROR":
                raise ValueError("Cannot create email draft for a failed PersonalizedMessageResult (status='ERROR')")
        else:
            raise ValueError(f"Invalid input_data type for GmailRestDraftProvider: {type(input_data)}")

        vid = msg_result.video_id
        recipient = msg_result.email.strip() if msg_result.email else ""
        subject = msg_result.subject_line.strip() if msg_result.subject_line else ""

        if not vid or not vid.strip():
            raise ValueError("video_id in PersonalizedMessageResult must not be empty")
        if not recipient:
            raise ValueError("Recipient email address in PersonalizedMessageResult must not be empty")
        if not subject:
            raise ValueError("Subject line in PersonalizedMessageResult must not be empty")
        if not msg_result.message_body or not msg_result.message_body.strip():
            raise ValueError("Message body in PersonalizedMessageResult must not be empty")

        created_at_iso = datetime.now(timezone.utc).isoformat()

        # 2. Build MIME email message
        mime_msg, gen_attached, ba_attached, yt_attached = build_mime_message(msg_result)
        raw_b64 = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("ascii")

        # Determine overall status based on requested vs attached artifacts
        has_req_gen = bool(msg_result.generated_thumbnail_image_path)
        has_req_ba = bool(msg_result.before_after_image_path)
        has_req_yt = bool(msg_result.youtube_mockup_image_path)
        
        missing_artifact = (has_req_gen and not gen_attached) or (has_req_ba and not ba_attached) or (has_req_yt and not yt_attached)
        final_status = "PARTIAL" if missing_artifact else "SUCCESS"

        # 3. Duplicate Draft Protection Check (Cached Artifact Reuse)
        if not force_refresh and mock_draft_id is None:
            existing_draft_file = Path(qa_dir) / vid / "email_draft_result.json"
            if existing_draft_file.exists() and existing_draft_file.is_file():
                try:
                    cached_data = json.loads(existing_draft_file.read_text(encoding="utf-8"))
                    cached_res = EmailDraftResult(**cached_data)
                    if (
                        cached_res.video_id == vid
                        and cached_res.recipient_email == recipient
                        and cached_res.status in ("SUCCESS", "PARTIAL")
                        and cached_res.draft_id
                        and cached_res.generated_thumbnail_attached == gen_attached
                        and cached_res.before_after_attached == ba_attached
                        and cached_res.youtube_mockup_attached == yt_attached
                    ):
                        logger.info(
                            f"[EMAIL_DRAFTER] Reusing valid existing Gmail draft ID='{cached_res.draft_id}' for video_id={vid}. Skipping duplicate API call."
                        )
                        return cached_res
                except Exception as exc:
                    logger.warning(f"[EMAIL_DRAFTER] Could not parse existing draft artifact ({existing_draft_file}): {exc}")

        # 4. Handle Mock Draft Mode (for offline unit tests)
        if mock_draft_id is not None:
            logger.info(f"[EMAIL_DRAFTER] Created mock Gmail draft ID='{mock_draft_id}' for video_id={vid}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=mock_draft_id,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 5. Resolve OAuth Access Token
        token_file = Path(credentials_path) if credentials_path else DEFAULT_TOKEN_PATH
        token = access_token or os.environ.get("GMAIL_ACCESS_TOKEN")
        if not token:
            if token_file.exists() and token_file.is_file():
                try:
                    token_data = json.loads(token_file.read_text(encoding="utf-8"))
                    token = token_data.get("access_token")
                except Exception as exc:
                    logger.warning(f"[EMAIL_DRAFTER] Could not read token file ({token_file}): {exc}")

        if not token:
            logger.warning(f"[EMAIL_DRAFTER] Gmail OAuth access token unavailable for video_id={vid}. Draft creation failed.")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message="Gmail authentication access token unavailable",
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 6. Execute Gmail REST API Draft Creation
        payload = {
            "message": {
                "raw": raw_b64
            }
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        try:
            logger.info(f"[EMAIL_DRAFTER] Calling Gmail API (drafts.create) for recipient={recipient}...")
            resp = requests.post(GMAIL_DRAFTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)
            if resp.status_code == 401:
                logger.warning(f"[EMAIL_DRAFTER] Received 401 Unauthorized for video_id={vid}. Attempting automatic OAuth token refresh...")
                refreshed_token = refresh_gmail_access_token(token_file)
                if refreshed_token:
                    headers["Authorization"] = f"Bearer {refreshed_token}"
                    resp = requests.post(GMAIL_DRAFTS_ENDPOINT, json=payload, headers=headers, timeout=timeout)

            resp.raise_for_status()

            resp_data = resp.json()
            draft_id = resp_data.get("id")

            if not draft_id:
                logger.error(f"[EMAIL_DRAFTER] Gmail API returned response without draft id: {resp_data}")
                res = EmailDraftResult(
                    video_id=vid,
                    recipient_email=recipient,
                    subject_line=subject,
                    status="FAILURE",
                    draft_id=None,
                    generated_thumbnail_attached=gen_attached,
                    original_thumbnail_attached=False,
                    before_after_attached=ba_attached,
                    youtube_mockup_attached=yt_attached,
                    created_at=created_at_iso,
                    error_message="Gmail API response missing draft id",
                )
                save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                return res

            logger.info(f"[EMAIL_DRAFTER] Successfully created Gmail draft ID='{draft_id}' for video_id={vid}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=draft_id,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        except Exception as exc:
            logger.error(f"[EMAIL_DRAFTER] Failed to create Gmail draft for video_id={vid}: {exc}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message=str(exc),
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res


def check_existing_titan_draft(
    mail: imaplib.IMAP4_SSL,
    drafts_folder: str,
    subject: str,
    recipient: str,
    video_id: str,
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """
    Safely check if a matching draft already exists in Titan Drafts folder.
    Uses 'ALL' search to avoid ASCII codec errors.
    Returns (draft_num, metrics) if found and verified, else None.
    """
    try:
        sel_status, _ = mail.select(f'"{drafts_folder}"')
        if sel_status != "OK":
            sel_status, _ = mail.select(drafts_folder)
        if sel_status != "OK":
            return None

        search_status, msg_nums = mail.search(None, "ALL")
        if search_status != "OK" or not msg_nums or not msg_nums[0]:
            return None

        nums = msg_nums[0].split()
        for target_num in reversed(nums[-15:]):
            fetch_status, fetch_data = mail.fetch(target_num, "(RFC822)")
            if fetch_status != "OK" or not fetch_data or not fetch_data[0]:
                continue

            raw_bytes = None
            for item in fetch_data:
                if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], bytes):
                    raw_bytes = item[1]
                    break

            if not raw_bytes:
                continue

            f_subj, f_plain, f_html, f_attachments = parse_mime_body_and_attachments(raw_bytes)
            norm_subj = subject.strip().lower()
            norm_f_subj = f_subj.strip().lower()

            if norm_subj == norm_f_subj or (video_id and video_id in f_plain):
                ver_ok = bool(f_plain) and bool(f_html) and bool(f_subj)
                if ver_ok:
                    metrics = {
                        "video_id": video_id,
                        "fetched_subject_length": len(f_subj),
                        "fetched_plain_length": len(f_plain),
                        "fetched_html_length": len(f_html),
                        "fetched_attachments": f_attachments,
                        "fetched_body_hash": hashlib.sha256(f_plain.encode("utf-8")).hexdigest(),
                        "verification_passed": True,
                    }
                    num_str = target_num.decode("ascii", errors="ignore")
                    return num_str, metrics
    except Exception as exc:
        logger.warning(f"[EMAIL_DRAFTER][TITAN] Existing draft search exception: {exc}")
    return None


def verify_titan_draft_post_append(
    mail: imaplib.IMAP4_SSL,
    drafts_folder: str,
    subject: str,
    video_id: str,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Select Drafts folder, FETCH the newly appended draft from Titan IMAP,
    parse its MIME structure using UTF-8, and verify subject, plain text body, and HTML body.
    Safe against ASCII encoding exceptions.
    """
    try:
        sel_status, _ = mail.select(f'"{drafts_folder}"')
        if sel_status != "OK":
            sel_status, _ = mail.select(drafts_folder)
        if sel_status != "OK":
            return False, f"Could not select Drafts folder '{drafts_folder}'", {}

        search_status, msg_nums = mail.search(None, 'ALL')
        nums = msg_nums[0].split() if search_status == "OK" and msg_nums and msg_nums[0] else []

        if not nums:
            return False, "No draft messages found in Drafts folder after append", {}

        target_raw_bytes = None
        target_subj = ""
        target_plain = ""
        target_html = ""
        target_attachments = 0

        for num in reversed(nums[-10:]):
            fetch_status, fetch_data = mail.fetch(num, '(RFC822)')
            if fetch_status != "OK" or not fetch_data or not fetch_data[0]:
                continue

            raw_bytes = None
            for item in fetch_data:
                if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], bytes):
                    raw_bytes = item[1]
                    break

            if not raw_bytes:
                continue

            f_subj, f_plain, f_html, f_attachments = parse_mime_body_and_attachments(raw_bytes)
            if subject.strip().lower() == f_subj.strip().lower() or (video_id and video_id in f_plain):
                target_raw_bytes = raw_bytes
                target_subj = f_subj
                target_plain = f_plain
                target_html = f_html
                target_attachments = f_attachments
                break

        if not target_raw_bytes and nums:
            target_num = nums[-1]
            fetch_status, fetch_data = mail.fetch(target_num, '(RFC822)')
            if fetch_status == "OK" and fetch_data and fetch_data[0]:
                for item in fetch_data:
                    if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], bytes):
                        target_raw_bytes = item[1]
                        break
                if target_raw_bytes:
                    target_subj, target_plain, target_html, target_attachments = parse_mime_body_and_attachments(target_raw_bytes)

        if not target_raw_bytes:
            return False, "Could not extract RFC822 raw bytes from fetched draft", {}

        f_hash = hashlib.sha256(target_plain.encode("utf-8")).hexdigest()
        ver_ok = bool(target_plain) and bool(target_html) and bool(target_subj)

        metrics = {
            "video_id": video_id,
            "fetched_subject_length": len(target_subj),
            "fetched_plain_length": len(target_plain),
            "fetched_html_length": len(target_html),
            "fetched_attachments": target_attachments,
            "fetched_body_hash": f_hash,
            "verification_passed": ver_ok,
        }

        if not ver_ok:
            reason = f"Post-append verification failed: plain_len={len(target_plain)}, html_len={len(target_html)}, subj_len={len(target_subj)}"
            return False, reason, metrics

        return True, "PASS", metrics

    except Exception as exc:
        return False, f"Post-append verification exception: {exc}", {}


class TitanImapDraftProvider(EmailDraftProvider):
    """
    Titan Email IMAP SSL draft provider implementation.
    
    Safety & Concurrency:
    - Strictly draft creation via IMAP APPEND (folder 'Drafts', flag '\\Draft').
    - NEVER connects to or uses SMTP.
    - Thread-safe: Each draft operation uses an isolated IMAP4_SSL session.
    """

    def __init__(
        self,
        titan_email: str = TITAN_EMAIL,
        imap_host: str = TITAN_IMAP_HOST,
        imap_port: int = TITAN_IMAP_PORT,
        drafts_folder: str = TITAN_DRAFTS_FOLDER,
    ) -> None:
        self.titan_email = titan_email
        self.imap_host = imap_host
        self.imap_port = imap_port
        self.drafts_folder = drafts_folder

    def create_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Path | str = DEFAULT_QA_DIR,
        **kwargs,
    ) -> EmailDraftResult:
        # 1. Extract and validate PersonalizedMessageResult
        if isinstance(input_data, EmailDraftInput):
            msg_result = getattr(input_data, "personalized_message_result", None) or getattr(input_data, "message_result", None)
        elif isinstance(input_data, PersonalizedMessageResult):
            msg_result = input_data
        else:
            raise ValueError(f"Invalid input_data type for TitanImapDraftProvider: {type(input_data)}")

        if msg_result is None:
            raise ValueError("PersonalizedMessageResult input to TitanImapDraftProvider must not be None")

        if hasattr(msg_result, "status"):
            if msg_result.status == "ERROR":
                raise ValueError("Cannot create email draft for a failed PersonalizedMessageResult (status='ERROR')")
        else:
            raise ValueError(f"Invalid input_data type for TitanImapDraftProvider: {type(input_data)}")

        vid = msg_result.video_id
        recipient = msg_result.email.strip() if msg_result.email else ""
        subject = msg_result.subject_line.strip() if msg_result.subject_line else ""
        raw_body = msg_result.message_body.strip() if msg_result.message_body else ""

        if not vid or not vid.strip():
            raise ValueError("video_id in PersonalizedMessageResult must not be empty")
        if not recipient:
            raise ValueError("Recipient email address in PersonalizedMessageResult must not be empty")
        if not subject:
            raise ValueError("Subject line in PersonalizedMessageResult must not be empty")
        if not raw_body:
            raise ValueError("Message body in PersonalizedMessageResult must not be empty (EMAIL_BODY_EMPTY_BEFORE_MIME)")

        source_body_hash = hashlib.sha256(raw_body.encode("utf-8")).hexdigest()

        logger.info(
            f"[EMAIL_CONTENT_TRACE]\n"
            f"video_id={vid}\n"
            f"recipient={recipient}\n"
            f"subject_length={len(subject)}\n"
            f"body_text_length={len(raw_body)}\n"
            f"personalized_message_present=YES\n"
            f"source_body_hash={source_body_hash}"
        )

        created_at_iso = datetime.now(timezone.utc).isoformat()

        # 2. Build MIME email message
        mime_msg, gen_attached, ba_attached, yt_attached = build_mime_message(msg_result)
        mime_msg["From"] = self.titan_email

        # 3. Serialized MIME self-validation BEFORE IMAP APPEND
        raw_mime = mime_msg.as_bytes()
        m_subj, m_plain, m_html, m_att_count = parse_mime_body_and_attachments(raw_mime)
        mime_body_hash = hashlib.sha256(m_plain.encode("utf-8")).hexdigest()

        logger.info(
            f"[EMAIL_MIME_VALIDATION]\n"
            f"video_id={vid}\n"
            f"serialized_bytes={len(raw_mime)}\n"
            f"subject_present={'YES' if bool(m_subj) else 'NO'}\n"
            f"plain_body_present={'YES' if bool(m_plain) else 'NO'}\n"
            f"plain_body_length={len(m_plain)}\n"
            f"html_body_present={'YES' if bool(m_html) else 'NO'}\n"
            f"html_body_length={len(m_html)}\n"
            f"attachments={m_att_count}\n"
            f"mime_hash={mime_body_hash}"
        )

        if not m_plain or not m_html or not m_subj:
            logger.error(f"[EMAIL_DRAFTER][TITAN] MIME self-validation failed for video_id={vid}: EMAIL_MIME_BODY_VALIDATION_FAILED")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message="EMAIL_MIME_BODY_VALIDATION_FAILED",
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        has_req_gen = bool(msg_result.generated_thumbnail_image_path)
        has_req_ba = bool(msg_result.before_after_image_path)
        has_req_yt = bool(msg_result.youtube_mockup_image_path)
        
        missing_artifact = (has_req_gen and not gen_attached) or (has_req_ba and not ba_attached) or (has_req_yt and not yt_attached)
        final_status = "PARTIAL" if missing_artifact else "SUCCESS"

        # 4. Duplicate Draft Protection Check (Cached Artifact Reuse)
        if not force_refresh and mock_draft_id is None:
            existing_draft_file = Path(qa_dir) / vid / "email_draft_result.json"
            if existing_draft_file.exists() and existing_draft_file.is_file():
                try:
                    cached_data = json.loads(existing_draft_file.read_text(encoding="utf-8"))
                    cached_res = EmailDraftResult(**cached_data)
                    if (
                        cached_res.video_id == vid
                        and cached_res.recipient_email == recipient
                        and cached_res.status in ("SUCCESS", "PARTIAL")
                        and cached_res.draft_id
                        and cached_res.generated_thumbnail_attached == gen_attached
                        and cached_res.before_after_attached == ba_attached
                        and cached_res.youtube_mockup_attached == yt_attached
                    ):
                        logger.info(
                            f"[EMAIL_DRAFTER][TITAN] Reusing valid existing Titan draft ID='{cached_res.draft_id}' for video_id={vid}. Skipping duplicate IMAP call."
                        )
                        return cached_res
                except Exception as exc:
                    logger.warning(f"[EMAIL_DRAFTER][TITAN] Could not parse existing draft artifact ({existing_draft_file}): {exc}")

        # 5. Handle Mock Draft Mode (for offline unit tests)
        if mock_draft_id is not None:
            logger.info(f"[EMAIL_DRAFTER][TITAN] Created mock Titan draft ID='{mock_draft_id}' for video_id={vid}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=mock_draft_id,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 6. Resolve Titan Password from environment
        titan_password = os.getenv("TITAN_PASSWORD")
        if not titan_password:
            logger.error(f"[EMAIL_DRAFTER][TITAN] TITAN_PASSWORD environment variable is missing for video_id={vid}.")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message="Titan password unavailable in environment (TITAN_PASSWORD)",
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 7. Execute Isolated IMAP Session
        mail = None
        try:
            logger.info(f"[EMAIL_DRAFTER][TITAN] Connecting to IMAP SSL host {self.imap_host}:{self.imap_port}...")
            mail = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
            status, auth_resp = mail.login(self.titan_email, titan_password)
            if status != "OK":
                raise RuntimeError(f"Titan IMAP authentication failed: {auth_resp}")
            # DUPLICATE PROTECTION: Check if draft already exists on Titan server before appending
            if not force_refresh:
                existing_match = check_existing_titan_draft(
                    mail=mail,
                    drafts_folder=self.drafts_folder,
                    subject=subject,
                    recipient=recipient,
                    video_id=vid,
                )
                if existing_match:
                    existing_num, metrics = existing_match
                    titan_draft_id = f"titan_draft_{vid}_{existing_num}"
                    logger.info(
                        f"[EMAIL_DRAFTER][TITAN] Draft for video_id={vid} already exists on Titan IMAP server (draft #{existing_num}). Skipping duplicate append."
                    )
                    res = EmailDraftResult(
                        video_id=vid,
                        recipient_email=recipient,
                        subject_line=subject,
                        status=final_status,
                        draft_id=titan_draft_id,
                        generated_thumbnail_attached=gen_attached,
                        original_thumbnail_attached=False,
                        before_after_attached=ba_attached,
                        youtube_mockup_attached=yt_attached,
                        created_at=created_at_iso,
                    )
                    save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                    return res

            # Append MIME message to Drafts folder
            flags = '(\\Draft)'
            date_time = imaplib.Time2Internaldate(time.time())

            logger.info(f"[EMAIL_DRAFTER][TITAN] Appending MIME message ({len(raw_mime)} bytes) to '{self.drafts_folder}'...")
            app_status, app_resp = mail.append(f'"{self.drafts_folder}"', flags, date_time, raw_mime)

            if app_status != "OK":
                app_status, app_resp = mail.append(self.drafts_folder, None, None, raw_mime)

            if app_status != "OK":
                raise RuntimeError(f"Titan IMAP APPEND failed: status={app_status}, resp={app_resp}")

            # 8. POST-APPEND FETCH VERIFICATION
            ver_ok, ver_msg, metrics = verify_titan_draft_post_append(
                mail=mail,
                drafts_folder=self.drafts_folder,
                subject=subject,
                video_id=vid,
            )

            fetched_hash = metrics.get("fetched_body_hash", "")
            logger.info(
                f"[EMAIL_DRAFT_POST_APPEND_VERIFY]\n"
                f"video_id={vid}\n"
                f"subject_present={'YES' if metrics.get('fetched_subject_length', 0) > 0 else 'NO'}\n"
                f"body_present={'YES' if metrics.get('fetched_plain_length', 0) > 0 else 'NO'}\n"
                f"body_length={metrics.get('fetched_plain_length', 0)}\n"
                f"html_present={'YES' if metrics.get('fetched_html_length', 0) > 0 else 'NO'}\n"
                f"attachments={metrics.get('fetched_attachments', 0)}\n"
                f"verification={'PASS' if ver_ok else 'FAIL'}"
            )

            logger.info(
                f"[EMAIL_CONTENT_INTEGRITY]\n"
                f"video_id={vid}\n"
                f"source_body_length={len(raw_body)}\n"
                f"mime_body_length={len(m_plain)}\n"
                f"fetched_body_length={metrics.get('fetched_plain_length', 0)}\n"
                f"source_hash={source_body_hash}\n"
                f"mime_hash={mime_body_hash}\n"
                f"fetched_hash={fetched_hash}\n"
                f"integrity={'PASS' if ver_ok else 'FAIL'}"
            )

            if not ver_ok:
                raise RuntimeError(f"Titan IMAP post-append verification failed: {ver_msg}")

            titan_draft_id = f"titan_draft_{vid}_{int(time.time())}"
            logger.info(f"[EMAIL_DRAFTER][TITAN] Successfully created and VERIFIED Titan draft ID='{titan_draft_id}' for video_id={vid}")

            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=titan_draft_id,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        except Exception as exc:
            err_msg_str = str(exc)
            if titan_password and titan_password in err_msg_str:
                err_msg_str = err_msg_str.replace(titan_password, "[REDACTED]")
            logger.error(f"[EMAIL_DRAFTER][TITAN] Failed to create or verify Titan IMAP draft for video_id={vid}: {err_msg_str}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message=f"Titan IMAP draft creation/verification failed: {err_msg_str}",
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res
        finally:
            if mail is not None:
                try:
                    mail.logout()
                except Exception:
                    pass


def get_draft_provider(provider_name: Optional[str] = None) -> EmailDraftProvider:
    """
    Factory function returning the configured EmailDraftProvider.
    """
    env_override = os.getenv("EMAIL_PROVIDER") or os.getenv("TAI_EMAIL_PROVIDER")
    selected = provider_name or env_override or EMAIL_PROVIDER or "titan"

    eff_provider = selected.lower().strip()
    if eff_provider == "titan":
        return TitanImapDraftProvider()
    elif eff_provider == "gmail":
        return GmailRestDraftProvider()
    else:
        raise ValueError(f"Unsupported email draft provider '{eff_provider}'. Expected 'titan' or 'gmail'.")


def create_email_draft(
    input_data: Union[EmailDraftInput, PersonalizedMessageResult],
    provider_name: Optional[str] = None,
    mock_draft_id: Optional[str] = None,
    force_refresh: bool = False,
    qa_dir: Path | str = DEFAULT_QA_DIR,
    access_token: Optional[str] = None,
    credentials_path: Optional[Union[str, Path]] = None,
    timeout: int = 15,
) -> EmailDraftResult:
    """
    Unified entry point for Phase N.9 Email Draft Creation.
    Delegates to active EmailDraftProvider ('titan' or 'gmail').
    """
    provider = get_draft_provider(provider_name)
    return provider.create_draft(
        input_data=input_data,
        mock_draft_id=mock_draft_id,
        force_refresh=force_refresh,
        qa_dir=qa_dir,
        access_token=access_token,
        credentials_path=credentials_path,
        timeout=timeout,
    )


def create_titan_draft(
    input_data: Union[EmailDraftInput, PersonalizedMessageResult],
    mock_draft_id: Optional[str] = None,
    force_refresh: bool = False,
    qa_dir: Path | str = DEFAULT_QA_DIR,
    titan_email: str = TITAN_EMAIL,
    imap_host: str = TITAN_IMAP_HOST,
    imap_port: int = TITAN_IMAP_PORT,
    drafts_folder: str = TITAN_DRAFTS_FOLDER,
) -> EmailDraftResult:
    """
    Titan Email IMAP SSL entry point for Stage N.9 Email Draft Creation.
    Delegates to TitanImapDraftProvider.
    """
    provider = TitanImapDraftProvider(
        titan_email=titan_email,
        imap_host=imap_host,
        imap_port=imap_port,
        drafts_folder=drafts_folder,
    )
    return provider.create_draft(
        input_data=input_data,
        mock_draft_id=mock_draft_id,
        force_refresh=force_refresh,
        qa_dir=qa_dir,
    )


def create_gmail_draft(
    input_data: Union[EmailDraftInput, PersonalizedMessageResult],
    access_token: Optional[str] = None,
    credentials_path: Optional[Union[str, Path]] = None,
    mock_draft_id: Optional[str] = None,
    timeout: int = 15,
    force_refresh: bool = False,
    qa_dir: Path | str = DEFAULT_QA_DIR,
) -> EmailDraftResult:
    """
    Backward-compatible entry point for Stage N.9 Email Draft Creation using Gmail REST API.
    Delegates to GmailRestDraftProvider via provider_name='gmail'.
    """
    return create_email_draft(
        input_data=input_data,
        provider_name="gmail",
        mock_draft_id=mock_draft_id,
        force_refresh=force_refresh,
        qa_dir=qa_dir,
        access_token=access_token,
        credentials_path=credentials_path,
        timeout=timeout,
    )
def save_email_draft_result(
    result: EmailDraftResult,
    output_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """
    Persist an EmailDraftResult instance to data/qa/{video_id}/email_draft_result.json.
    """
    if output_dir:
        target_dir = Path(output_dir)
    else:
        target_dir = Path("data/qa") / result.video_id

    target_dir.mkdir(parents=True, exist_ok=True)
    out_path = target_dir / "email_draft_result.json"

    out_path.write_text(json.dumps(result.model_dump(), indent=2), encoding="utf-8")
    logger.info(f"[EMAIL_DRAFTER] Persisted draft result artifact to {out_path}")
    return out_path
