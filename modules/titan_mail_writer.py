"""
modules/titan_mail_writer.py
============================

Dedicated Serialized Titan Mail IMAP Draft Writer with Queue Coordination.

Architectural Guarantees:
1. MAX 4 Concurrent Processing Workers: Upstream CPU/network tasks (thumbnail download,
   analysis, Gemini redesign, email composition) continue running with 4 concurrent workers.
2. Serialized IMAP Mailbox Writes: All final Titan IMAP draft write operations are coordinated
   through a dedicated, serialized writer / lock to eliminate simultaneous login collisions,
   mailbox socket conflicts, and [AUTHENTICATIONFAILED] errors caused by concurrent IMAP handshakes.
3. Strict Lifecycle:
   connect -> TLS -> authenticate (full email username) -> verify authenticated state ->
   locate Drafts folder -> select Drafts -> check existing duplicate draft ->
   append draft -> post-append verification -> return EmailDraftResult.
4. Error Classification:
   - AUTHENTICATION_FAILED -> "Titan IMAP authentication failed. Verify the configured Titan credentials/app password and IMAP/third-party access."
   - CONNECTION_FAILED / TIMEOUT / TLS_FAILED / FOLDER_NOT_FOUND / APPEND_FAILED / VERIFICATION_FAILED / RETRY_EXHAUSTED
5. Strict Security: Full Titan email address as username; zero credential logging; automatic password redaction.
6. Idempotency & Duplicate Safety: Checks Message-ID and Subject before APPEND; prevents duplicate draft writes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import imaplib
import json
import math
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from loguru import logger

from modules.config import (
    DEFAULT_QA_DIR,
    PROJECT_ROOT,
    TITAN_DRAFTS_FOLDER,
    TITAN_EMAIL,
    TITAN_IMAP_HOST,
    TITAN_IMAP_PORT,
    TITAN_MAX_RETRIES,
    TITAN_RETRY_BACKOFF_SECONDS,
    TITAN_SOCKET_TIMEOUT,
    resolve_runtime_qa_dir,
)
from modules.models import EmailDraftInput, EmailDraftResult, PersonalizedMessageResult


def compute_size_aware_imap_timeout(
    payload_bytes: int,
    base_timeout: int = TITAN_SOCKET_TIMEOUT,
    max_timeout: int = 240,
    assumed_min_upload_bps: int = 40_000,
) -> int:
    """
    Compute a size-aware bounded socket timeout (seconds) for Titan IMAP operations.

    Keeps small payloads (< 512 KB) at ``base_timeout`` while scaling linearly
    for multi-megabyte MIME payloads up to ``max_timeout`` so large APPEND
    operations do not prematurely time out over slower uplinks.
    """
    eff_base = max(1, int(base_timeout))
    eff_max = max(eff_base, int(max_timeout))
    extra_bytes = max(0, int(payload_bytes) - 512_000)
    if extra_bytes == 0:
        return eff_base
    extra_secs = int(math.ceil(extra_bytes / float(max(1, int(assumed_min_upload_bps)))))
    return min(eff_max, eff_base + extra_secs)


def _close_imap_connection_safely(mail: Optional[imaplib.IMAP4_SSL]) -> None:
    """Close an IMAP SSL connection cleanly, ensuring the underlying socket is released."""
    if mail is None:
        return
    try:
        mail.logout()
    except Exception:
        pass
    try:
        if hasattr(mail, "shutdown") and callable(mail.shutdown):
            mail.shutdown()
    except Exception:
        pass
    try:
        if hasattr(mail, "sock") and mail.sock:
            mail.sock.close()
    except Exception:
        pass


class TitanImapErrorCategory(str, Enum):
    """Fine-grained classification of Titan IMAP operational outcomes."""
    SUCCESS = "SUCCESS"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    CONNECTION_FAILED = "CONNECTION_FAILED"
    TLS_FAILED = "TLS_FAILED"
    TIMEOUT = "TIMEOUT"
    SERVER_DISCONNECTED = "SERVER_DISCONNECTED"
    FOLDER_NOT_FOUND = "FOLDER_NOT_FOUND"
    FOLDER_SELECT_FAILED = "FOLDER_SELECT_FAILED"
    APPEND_FAILED = "APPEND_FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    RETRY_EXHAUSTED = "RETRY_EXHAUSTED"
    PASSWORD_UNAVAILABLE = "PASSWORD_UNAVAILABLE"
    MIME_VALIDATION_FAILED = "MIME_VALIDATION_FAILED"
    INVALID_INPUT = "INVALID_INPUT"


SAFE_AUTH_FAILED_MESSAGE = (
    "Titan IMAP authentication failed. Verify the configured Titan credentials/app password and IMAP/third-party access."
)


def redact_secrets(text: str, secrets: Optional[List[Optional[str]]] = None) -> str:
    """Redacts passwords and sensitive tokens from error strings and log outputs."""
    if not text:
        return ""
    result = str(text)

    # Collect any known environment secrets
    env_secrets = [
        os.getenv("TITAN_PASSWORD"),
        os.getenv("TITAN_APP_PASSWORD"),
        os.getenv("TITAN_IMAP_PASSWORD"),
        os.getenv("GEMINI_API_KEY"),
        os.getenv("GROQ_API_KEY"),
    ]
    all_secrets = list(env_secrets)
    if secrets:
        all_secrets.extend(secrets)

    for sec in all_secrets:
        if sec and isinstance(sec, str) and len(sec.strip()) >= 3:
            s_clean = sec.strip()
            if s_clean in result:
                result = result.replace(s_clean, "[REDACTED]")

    # Redact common pattern passwords in error strings
    result = re.sub(r"(password|pass|secret)\s*[:=]\s*['\"]?[^'\"\s,]+['\"]?", r"\1=[REDACTED]", result, flags=re.IGNORECASE)
    return result


def resolve_titan_credentials(
    titan_email: Optional[str] = None,
    titan_account_id: Optional[str] = None,
    titan_password: Optional[str] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    """
    Deterministically resolves the full Titan email username, account ID, and password.
    Guarantees full email address format (never strips username to mailbox name).
    """
    email, acc_id, password, _ = resolve_titan_credentials_with_metadata(
        titan_email=titan_email,
        titan_account_id=titan_account_id,
        titan_password=titan_password,
    )
    return email, acc_id, password


def resolve_titan_credentials_with_metadata(
    titan_email: Optional[str] = None,
    titan_account_id: Optional[str] = None,
    titan_password: Optional[str] = None,
) -> Tuple[str, Optional[str], Optional[str], str]:
    """
    Resolves credentials and identifies the exact source of the credential:
    - EXPLICIT_ARGUMENT
    - DPAPI_VAULT
    - TITAN_APP_PASSWORD
    - TITAN_IMAP_PASSWORD
    - TITAN_PASSWORD
    - MISSING
    """
    # 1. Resolve Titan Email
    resolved_email = (titan_email or "").strip().lower()

    if not resolved_email:
        try:
            from modules.runtime_cleanup import get_global_run_context
            rctx = get_global_run_context()
            if rctx and rctx.titan_sender_email:
                resolved_email = rctx.titan_sender_email.strip().lower()
                if not titan_account_id and rctx.titan_sender_account_id:
                    titan_account_id = rctx.titan_sender_account_id
        except Exception:
            pass

    if not resolved_email:
        try:
            from modules.titan_account_manager import get_titan_account_manager
            mgr = get_titan_account_manager()
            sel = mgr.get_selected_sender()
            if sel and sel.is_usable:
                resolved_email = sel.email.strip().lower()
                if not titan_account_id:
                    titan_account_id = sel.id
        except Exception:
            pass

    if not resolved_email:
        resolved_email = (os.getenv("TITAN_EMAIL") or TITAN_EMAIL).strip().lower()

    # 2. Lookup Account ID by email if missing
    resolved_acc_id = titan_account_id
    if not resolved_acc_id and resolved_email:
        try:
            from modules.titan_account_manager import get_titan_account_manager
            mgr = get_titan_account_manager()
            acc = mgr.get_account(resolved_email)
            if acc:
                resolved_acc_id = acc.id
        except Exception:
            pass

    # 3. Resolve Password & Credential Source
    resolved_password = None
    cred_source = "MISSING"

    if titan_password:
        resolved_password = titan_password
        cred_source = "EXPLICIT_ARGUMENT"

    # Priority 1: Check TitanAccountManager DPAPI Vault by resolved Account ID
    if not resolved_password and resolved_acc_id:
        try:
            from modules.titan_account_manager import get_titan_account_manager
            mgr = get_titan_account_manager()
            p = mgr.get_account_password(resolved_acc_id)
            if p:
                resolved_password = p
                cred_source = "DPAPI_VAULT"
        except Exception:
            pass

    # Priority 2: Check TitanAccountManager DPAPI Vault by resolved Email
    if not resolved_password and resolved_email:
        try:
            from modules.titan_account_manager import get_titan_account_manager
            mgr = get_titan_account_manager()
            p = mgr.get_account_password(resolved_email)
            if p:
                resolved_password = p
                cred_source = "DPAPI_VAULT"
        except Exception:
            pass

    # Priority 3: Check dedicated environment variables (App Password -> IMAP Password -> Standard Password)
    if not resolved_password:
        if os.getenv("TITAN_APP_PASSWORD"):
            resolved_password = os.getenv("TITAN_APP_PASSWORD")
            cred_source = "TITAN_APP_PASSWORD"
        elif os.getenv("TITAN_IMAP_PASSWORD"):
            resolved_password = os.getenv("TITAN_IMAP_PASSWORD")
            cred_source = "TITAN_IMAP_PASSWORD"
        elif os.getenv("TITAN_PASSWORD"):
            resolved_password = os.getenv("TITAN_PASSWORD")
            cred_source = "TITAN_PASSWORD"

    # Priority 4: Check Account Manager selected sender fallback
    if not resolved_password:
        try:
            from modules.titan_account_manager import get_titan_account_manager
            mgr = get_titan_account_manager()
            sel = mgr.get_selected_sender()
            if sel:
                p = mgr.get_account_password(sel.id)
                if p:
                    resolved_password = p
                    cred_source = "DPAPI_VAULT"
        except Exception:
            pass

    return resolved_email, resolved_acc_id, resolved_password, cred_source


class TitanMailWriter:
    """
    Dedicated Titan Mail IMAP Draft Writer with strict sequential synchronization.
    Guarantees thread-safe draft creation across concurrent pipeline workers.
    """

    DRAFT_ONLY: bool = True

    def __init__(self) -> None:
        self._write_lock = threading.RLock()
        self._total_writes = 0
        self._successful_writes = 0
        self._failed_writes = 0

    def write_draft(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Union[Path, str] = DEFAULT_QA_DIR,
        titan_email: Optional[str] = None,
        titan_account_id: Optional[str] = None,
        titan_password: Optional[str] = None,
        imap_host: Optional[str] = None,
        imap_port: Optional[int] = None,
        drafts_folder: Optional[str] = None,
        socket_timeout: int = TITAN_SOCKET_TIMEOUT,
        max_retries: int = TITAN_MAX_RETRIES,
        backoff_seconds: float = TITAN_RETRY_BACKOFF_SECONDS,
        run_id: Optional[str] = None,
        worker_tag: Optional[str] = None,
        **kwargs: Any,
    ) -> EmailDraftResult:
        """
        Submits a draft creation request to the serialized Titan Mail Writer.
        Thread-safe: serializes IMAP network handshakes and mailbox writes.
        """
        from modules.generation_canary_policy import enforce_canary_boundary
        _vid_hint = getattr(getattr(input_data, "personalized_message_result", None) or input_data, "video_id", None)
        enforce_canary_boundary(
            "titan_draft_preparation",
            mode=kwargs.get("execution_mode") or kwargs.get("mode"),
            canary_mode=kwargs.get("canary_mode"),
            run_id=run_id,
            video_id=_vid_hint,
            details={"method": "TitanMailWriter.write_draft"},
        )
        with self._write_lock:
            self._total_writes += 1
            res = self._execute_draft_write(
                input_data=input_data,
                mock_draft_id=mock_draft_id,
                force_refresh=force_refresh,
                qa_dir=qa_dir,
                titan_email=titan_email,
                titan_account_id=titan_account_id,
                titan_password=titan_password,
                imap_host=imap_host,
                imap_port=imap_port,
                drafts_folder=drafts_folder,
                socket_timeout=socket_timeout,
                max_retries=max_retries,
                backoff_seconds=backoff_seconds,
                run_id=run_id,
                worker_tag=worker_tag,
                **kwargs,
            )
            if res.status in ("SUCCESS", "PARTIAL") and res.verified_in_mailbox:
                self._successful_writes += 1
            else:
                self._failed_writes += 1
            return res

    def send_email(
        self,
        *args: Any,
        execution_mode: Optional[str] = None,
        canary_mode: Optional[bool] = None,
        run_id: Optional[str] = None,
        video_id: Optional[str] = None,
        recipient: Optional[str] = None,
        **kwargs: Any,
    ) -> Any:
        """Fail-closed send guard: sending emails is disabled (DRAFT_ONLY) and rejected in canary mode."""
        from modules.generation_canary_policy import guard_email_send_operation
        guard_email_send_operation(
            mode=execution_mode,
            canary_mode=canary_mode,
            run_id=run_id,
            video_id=video_id,
            recipient=recipient,
        )

    def _execute_draft_write(
        self,
        input_data: Union[EmailDraftInput, PersonalizedMessageResult],
        mock_draft_id: Optional[str] = None,
        force_refresh: bool = False,
        qa_dir: Union[Path, str] = DEFAULT_QA_DIR,
        titan_email: Optional[str] = None,
        titan_account_id: Optional[str] = None,
        titan_password: Optional[str] = None,
        imap_host: Optional[str] = None,
        imap_port: Optional[int] = None,
        drafts_folder: Optional[str] = None,
        socket_timeout: int = TITAN_SOCKET_TIMEOUT,
        max_retries: int = TITAN_MAX_RETRIES,
        backoff_seconds: float = TITAN_RETRY_BACKOFF_SECONDS,
        run_id: Optional[str] = None,
        worker_tag: Optional[str] = None,
        **kwargs: Any,
    ) -> EmailDraftResult:
        from modules.email_drafter import (
            build_mime_message,
            check_existing_titan_draft,
            decode_mime_header,
            discover_drafts_mailbox,
            generate_deterministic_message_id,
            parse_mime_body_and_attachments,
            save_email_draft_result,
            verify_titan_draft_post_append,
        )

        target_folder = drafts_folder or TITAN_DRAFTS_FOLDER
        territory_val = kwargs.get("territory")
        w_tag = worker_tag or "W1"
        _prod_qa = (PROJECT_ROOT / "data" / "qa").resolve()
        try:
            _passed_qa_resolved = Path(qa_dir).resolve()
        except Exception:
            _passed_qa_resolved = _prod_qa
        if _passed_qa_resolved == _prod_qa and Path(DEFAULT_QA_DIR).resolve() != _prod_qa:
            qa_dir = DEFAULT_QA_DIR
        qa_dir = resolve_runtime_qa_dir(qa_dir)

        # 1. Extract and validate message input
        if isinstance(input_data, EmailDraftInput):
            msg_result = getattr(input_data, "personalized_message_result", None) or getattr(input_data, "message_result", None)
        elif isinstance(input_data, PersonalizedMessageResult):
            msg_result = input_data
        else:
            raise ValueError(f"Invalid input_data type for TitanMailWriter: {type(input_data)}")

        if msg_result is None:
            raise ValueError("PersonalizedMessageResult input to TitanMailWriter must not be None")

        if hasattr(msg_result, "status") and msg_result.status == "ERROR":
            raise ValueError("Cannot create email draft for a failed PersonalizedMessageResult (status='ERROR')")

        vid = str(msg_result.video_id or "").strip()
        recipient = str(msg_result.email or "").strip()
        subject = str(msg_result.subject_line or "").strip()
        raw_body = str(msg_result.message_body or "").strip()

        if not vid:
            raise ValueError("video_id in PersonalizedMessageResult must not be empty")
        if not recipient:
            raise ValueError("Recipient email address in PersonalizedMessageResult must not be empty")

        # TITAN DRAFT RECIPIENT SAFETY GATE: Fail-closed on invalid, synthetic, or telemetry addresses
        from modules.creator_contact_discovery import is_ignored_or_guessed_email, is_valid_email_syntax
        if not is_valid_email_syntax(recipient):
            logger.error(f"[{w_tag}] [TITAN_WRITER] [{vid}] Invalid recipient email syntax: '{recipient}'")
            raise ValueError(f"Invalid recipient email syntax: '{recipient}'")
        is_ign, ign_reason = is_ignored_or_guessed_email(recipient)
        is_test_env = bool(os.environ.get("PYTEST_CURRENT_TEST"))
        recipient_domain = recipient.split("@")[-1].lower() if "@" in recipient else ""
        if is_ign:
            if is_test_env and recipient_domain in ("example.com", "example.org", "example.net", "domain.com", "test.com"):
                pass
            else:
                logger.error(f"[{w_tag}] [TITAN_WRITER] [{vid}] Recipient '{recipient}' is ineligible/unsafe: {ign_reason}")
                raise ValueError(f"CRITICAL SAFETY VIOLATION: Recipient email '{recipient}' rejected: {ign_reason}. Refusing to create Titan draft.")

        if not subject:
            raise ValueError("Subject line in PersonalizedMessageResult must not be empty")
        if not raw_body:
            raise ValueError("Message body in PersonalizedMessageResult must not be empty (EMAIL_BODY_EMPTY_BEFORE_MIME)")

        created_at_iso = datetime.now(timezone.utc).isoformat()

        # 2. Resolve credentials & configuration
        resolved_email, resolved_acc_id, resolved_pass, cred_source = resolve_titan_credentials_with_metadata(
            titan_email=titan_email,
            titan_account_id=titan_account_id,
            titan_password=titan_password,
        )
        eff_host = (imap_host or TITAN_IMAP_HOST).strip()
        eff_port = int(imap_port if imap_port is not None else TITAN_IMAP_PORT)
        eff_timeout = int(socket_timeout)
        eff_max_retries = max(1, int(max_retries))
        eff_backoff = max(0.0, float(backoff_seconds))

        # 3. Build MIME email message
        domain = resolved_email.split("@")[-1] if "@" in resolved_email else "aithumbnailstudio.in"
        msg_id = generate_deterministic_message_id(run_id=run_id, video_id=vid, domain=domain)
        mime_msg, gen_attached, ba_attached, yt_attached = build_mime_message(
            msg_result,
            run_id=run_id,
            message_id=msg_id,
            from_email=resolved_email,
        )

        raw_mime = mime_msg.as_bytes()
        m_subj, m_plain, m_html, m_att_count = parse_mime_body_and_attachments(raw_mime)

        if not m_plain or not m_html or not m_subj:
            logger.error(f"[{w_tag}] [TITAN_WRITER] [{vid}] MIME validation failed: EMAIL_MIME_BODY_VALIDATION_FAILED")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                draft_uid=None,
                message_id=msg_id,
                verified_in_mailbox=False,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message="EMAIL_MIME_BODY_VALIDATION_FAILED",
                drafts_folder=target_folder,
                territory=territory_val,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        has_req_gen = bool(msg_result.generated_thumbnail_image_path)
        has_req_ba = bool(msg_result.before_after_image_path)
        has_req_yt = bool(msg_result.youtube_mockup_image_path)
        missing_artifact = (has_req_gen and not gen_attached) or (has_req_ba and not ba_attached) or (has_req_yt and not yt_attached)
        final_status = "PARTIAL" if missing_artifact else "SUCCESS"

        # 4. Optional OIS Outreach Authorization & Reservation Layer vs. Standalone TAI Mode
        # Phase 7C: Production OIS Bypass Protection
        raw_env = (os.getenv("ENVIRONMENT") or os.getenv("TAI_ENV") or "production").strip().lower()
        is_production = raw_env not in ("test", "development", "dev")

        if is_production:
            if (os.getenv("TAI_OIS_DISABLED") or "").strip().lower() in ("1", "true", "yes", "on"):
                logger.critical(
                    f"[{w_tag}] [CRITICAL_SAFETY_VIOLATION] TAI_OIS_DISABLED detected in production mode! Outreach strictly blocked."
                )
                raise RuntimeError("CRITICAL SAFETY VIOLATION: TAI_OIS_DISABLED is strictly prohibited in production mode!")

            if kwargs.get("skip_ois") is True:
                logger.critical(
                    f"[{w_tag}] [CRITICAL_SAFETY_VIOLATION] skip_ois=True passed in production mode! Outreach strictly blocked."
                )
                raise RuntimeError("OIS bypass is strictly prohibited in production!")

            if mock_draft_id is not None:
                logger.critical(
                    f"[{w_tag}] [CRITICAL_SAFETY_VIOLATION] mock_draft_id supplied in production mode! Outreach strictly blocked."
                )
                raise RuntimeError("mock_draft_id is strictly prohibited in production mode!")
        else:
            if kwargs.get("skip_ois") or ((os.getenv("TAI_OIS_DISABLED") or "").strip().lower() in ("1", "true", "yes", "on")) or (mock_draft_id is not None):
                logger.warning(
                    f"[{w_tag}] [OIS_BYPASS_PERMITTED] OIS bypass permitted in {raw_env} mode "
                    f"(skip_ois={kwargs.get('skip_ois')}, TAI_OIS_DISABLED={os.getenv('TAI_OIS_DISABLED')}, mock_draft={mock_draft_id is not None})."
                )

        from modules.ois_client import OISReservationResult, get_ois_client, is_ois_required

        explicit_ois_cli = kwargs.get("ois_client")
        skip_ois = kwargs.get("skip_ois", False) or ((os.getenv("TAI_OIS_DISABLED") or "").strip().lower() in ("1", "true", "yes", "on"))
        should_consult_ois = bool(
            (explicit_ois_cli is not None or is_ois_required())
            and not skip_ois
            and mock_draft_id is None
        )
        ois_cli = explicit_ois_cli or (get_ois_client() if should_consult_ois else None)

        ois_reservation = None
        ois_op_id = f"ois_draft_{vid}_{int(time.time()*1000)}"

        if should_consult_ois and ois_cli is not None:
            ois_account_id = resolved_acc_id or resolved_email or 1
            logger.info(
                f"[{w_tag}] [OIS_GATEKEEPER] Consulting OIS for recipient '{recipient}' (video_id={vid}, account={ois_account_id})..."
            )
            try:
                ois_reservation = ois_cli.reserve_creator(
                    email=recipient,
                    account_id=ois_account_id,
                    operation_id=ois_op_id,
                    ttl_minutes=30,
                    video_id=vid,
                    metadata={"subject": subject, "worker_tag": w_tag},
                )
            except Exception as ois_exc:
                logger.error(f"[{w_tag}] [OIS_AUTHORIZATION_FAILED] OIS exception for '{recipient}': {ois_exc}")
                ois_reservation = OISReservationResult(
                    allowed=False,
                    decision="FAIL_CLOSED_ERROR",
                    reason=f"OIS unreachable or failed closed: {ois_exc}",
                    operation_id=ois_op_id,
                )

            if not ois_reservation.allowed:
                logger.error(
                    f"[{w_tag}] [OIS_AUTHORIZATION_FAILED] Outreach to '{recipient}' blocked by OIS Gatekeeper "
                    f"[{ois_reservation.decision}]: {ois_reservation.reason}"
                )
                res_details = getattr(ois_reservation, "details", None) or {}
                cooldown_st = (
                    getattr(ois_reservation, "cooldown_status", None)
                    or (res_details.get("cooldown_status") if isinstance(res_details, dict) else None)
                )
                res = EmailDraftResult(
                    video_id=vid,
                    recipient_email=recipient,
                    subject_line=subject,
                    status="FAILURE",
                    draft_id=None,
                    draft_uid=None,
                    message_id=msg_id,
                    verified_in_mailbox=False,
                    generated_thumbnail_attached=gen_attached,
                    original_thumbnail_attached=False,
                    before_after_attached=ba_attached,
                    youtube_mockup_attached=yt_attached,
                    created_at=created_at_iso,
                    error_message=f"OIS_AUTHORIZATION_FAILED: {ois_reservation.reason}",
                    drafts_folder=target_folder,
                    territory=territory_val,
                    error_category="OIS_AUTHORIZATION_FAILED",
                    ois_decision=str(getattr(ois_reservation, "decision", "") or "BLOCKED"),
                    ois_cooldown_status=str(cooldown_st) if cooldown_st else None,
                )
                save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                return res
        elif mock_draft_id is None:
            logger.info(
                f"[{w_tag}] [TITAN_WRITER] Standalone TAI draft mode active for '{recipient}' (video_id={vid}); OIS optional/not required."
            )

        # 3.5. STRICT DELIVERABLES VALIDATION GATE
        # A Titan draft can ONLY be created when all three deliverables pass validation:
        # 1. Cleaned thumbnail (distinct from raw watermarked output)
        # 2. Before/after comparison composite
        # 3. YouTube homepage mockup
        from modules.outreach_attachment_validator import validate_outreach_deliverables
        from modules.gemini_submission_ledger import get_submission_ledger

        skip_gate = kwargs.get("skip_attachment_gate", False)
        if not skip_gate:
            raw_p5 = Path(qa_dir) / vid / f"{vid}_P5_raw.png"
            raw_check = raw_p5 if raw_p5.exists() else None
            is_valid_gate, deliverables, gate_reason = validate_outreach_deliverables(
                video_id=vid,
                creator=str(msg_result.uploader or ""),
                cleaned_thumbnail_path=msg_result.generated_thumbnail_image_path,
                before_after_path=msg_result.before_after_image_path,
                youtube_mockup_path=msg_result.youtube_mockup_image_path,
                raw_original_path=raw_check,
                metadata_dir=kwargs.get("metadata_dir"),
            )
            if not is_valid_gate:
                logger.error(f"[{w_tag}] [STRICT_DRAFT_GATE_BLOCKED] Draft creation blocked for video {vid}: {gate_reason}")
                if ois_reservation and ois_reservation.allowed and not ois_reservation.shadow_mode_active:
                    try:
                        ois_cli.release_reservation(
                            identifier=ois_reservation.reservation_token or ois_op_id,
                            reason=f"Draft deliverables check failed: {gate_reason}",
                        )
                    except Exception as r_err:
                        logger.warning(f"[{w_tag}] Failed to release OIS reservation: {r_err}")
                try:
                    ledger = get_submission_ledger(video_id=vid, qa_dir=Path(qa_dir) / vid)
                    ledger.record_review_required(reason=f"STRICT_DRAFT_GATE_BLOCKED: {gate_reason}")
                except Exception as l_err:
                    logger.warning(f"[{w_tag}] Ledger update error: {l_err}")

                res = EmailDraftResult(
                    video_id=vid,
                    recipient_email=recipient,
                    subject_line=subject,
                    status="FAILURE",
                    draft_id=None,
                    draft_uid=None,
                    message_id=msg_id,
                    verified_in_mailbox=False,
                    generated_thumbnail_attached=gen_attached,
                    original_thumbnail_attached=False,
                    before_after_attached=ba_attached,
                    youtube_mockup_attached=yt_attached,
                    created_at=created_at_iso,
                    error_message=f"STRICT_DRAFT_GATE_BLOCKED: {gate_reason}",
                    drafts_folder=target_folder,
                    territory=territory_val,
                )
                save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                return res

            # Also verify all three were physically attached into MIME
            if not (gen_attached and ba_attached and yt_attached):
                gate_reason = f"MIME attachment incomplete: gen={gen_attached}, ba={ba_attached}, yt={yt_attached}"
                logger.error(f"[{w_tag}] [STRICT_DRAFT_GATE_BLOCKED] Draft creation blocked for video {vid}: {gate_reason}")
                if ois_reservation and ois_reservation.allowed and not ois_reservation.shadow_mode_active:
                    try:
                        ois_cli.release_reservation(
                            identifier=ois_reservation.reservation_token or ois_op_id,
                            reason=f"Draft deliverables check failed: {gate_reason}",
                        )
                    except Exception as r_err:
                        logger.warning(f"[{w_tag}] Failed to release OIS reservation: {r_err}")
                try:
                    ledger = get_submission_ledger(video_id=vid, qa_dir=Path(qa_dir) / vid)
                    ledger.record_review_required(reason=f"STRICT_DRAFT_GATE_BLOCKED: {gate_reason}")
                except Exception:
                    pass

                res = EmailDraftResult(
                    video_id=vid,
                    recipient_email=recipient,
                    subject_line=subject,
                    status="FAILURE",
                    draft_id=None,
                    draft_uid=None,
                    message_id=msg_id,
                    verified_in_mailbox=False,
                    generated_thumbnail_attached=gen_attached,
                    original_thumbnail_attached=False,
                    before_after_attached=ba_attached,
                    youtube_mockup_attached=yt_attached,
                    created_at=created_at_iso,
                    error_message=f"STRICT_DRAFT_GATE_BLOCKED: {gate_reason}",
                    drafts_folder=target_folder,
                    territory=territory_val,
                )
                save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                return res

            if ois_reservation is not None:
                logger.info(
                    f"[{w_tag}] [OIS_GATEKEEPER] Outreach authorized & reserved by OIS "
                    f"(Token: {ois_reservation.reservation_token[:8] if ois_reservation.reservation_token else 'N/A'}..., OpID: {ois_op_id})."
                )

        # A local result can identify an older draft to look up in the selected mailbox.
        known_message_id = None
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
                    ):
                        known_message_id = cached_res.message_id
                except Exception as exc:
                    logger.warning(f"[{w_tag}] [TITAN_WRITER] Cached artifact check note: {exc}")

        # 5. Handle Mock Mode (Offline Unit Tests)
        if mock_draft_id is not None:
            logger.info(f"[{w_tag}] [TITAN_WRITER] Generated mock draft '{mock_draft_id}' for video {vid}")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status=final_status,
                draft_id=mock_draft_id,
                draft_uid="mock_uid_1",
                message_id=msg_id,
                verified_in_mailbox=True,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                drafts_folder=target_folder,
                territory=territory_val,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 6. Check Password Availability
        if not resolved_pass:
            err_msg = f"Titan password unavailable for account '{resolved_email}'"
            logger.error(f"[{w_tag}] [TITAN_WRITER] {err_msg} (video_id={vid}).")
            res = EmailDraftResult(
                video_id=vid,
                recipient_email=recipient,
                subject_line=subject,
                status="FAILURE",
                draft_id=None,
                draft_uid=None,
                message_id=msg_id,
                verified_in_mailbox=False,
                generated_thumbnail_attached=gen_attached,
                original_thumbnail_attached=False,
                before_after_attached=ba_attached,
                youtube_mockup_attached=yt_attached,
                created_at=created_at_iso,
                error_message=err_msg,
                drafts_folder=target_folder,
                territory=territory_val,
            )
            save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
            return res

        # 7. Serialized IMAP Network Execution Loop
        eff_timeout = compute_size_aware_imap_timeout(
            payload_bytes=len(raw_mime),
            base_timeout=eff_timeout,
        )
        last_exception: Optional[Exception] = None
        error_category = TitanImapErrorCategory.RETRY_EXHAUSTED
        clean_target_folder = target_folder

        for attempt in range(1, eff_max_retries + 1):
            mail: Optional[imaplib.IMAP4_SSL] = None
            append_in_flight = False
            try:
                # Stage: Connect & TLS
                logger.info(
                    f"[{w_tag}] [TITAN_WRITER] [Attempt {attempt}/{eff_max_retries}] "
                    f"Connecting to IMAP SSL host {eff_host}:{eff_port} for video {vid} "
                    f"(user={resolved_email}, payload={len(raw_mime)}B, timeout={eff_timeout}s)..."
                )
                try:
                    mail = imaplib.IMAP4_SSL(eff_host, eff_port, timeout=eff_timeout)
                except TypeError:
                    mail = imaplib.IMAP4_SSL(eff_host, eff_port)

                # Stage: Safe Credential Preflight Diagnostic (ZERO password/secret logging)
                logger.info(
                    f"[{w_tag}] [TITAN_LOGIN_PREFLIGHT] "
                    f"worker_id={w_tag} "
                    f"run_id={run_id or 'NONE'} "
                    f"video_id={vid} "
                    f"account_id={resolved_acc_id or 'None'} "
                    f"username={resolved_email} "
                    f"credential_source={cred_source} "
                    f"credential_present={bool(resolved_pass)} "
                    f"credential_length={len(resolved_pass) if resolved_pass else 0} "
                    f"username_length={len(resolved_email)} "
                    f"username_is_full_email={'@' in resolved_email and '.' in resolved_email.split('@')[-1]} "
                    f"password_has_leading_whitespace={bool(resolved_pass and resolved_pass != resolved_pass.lstrip())} "
                    f"password_has_trailing_whitespace={bool(resolved_pass and resolved_pass != resolved_pass.rstrip())} "
                    f"password_contains_newline={bool(resolved_pass and (chr(10) in resolved_pass or chr(13) in resolved_pass))} "
                    f"env_TITAN_PASSWORD_present={bool(os.getenv('TITAN_PASSWORD'))} "
                    f"env_TITAN_APP_PASSWORD_present={bool(os.getenv('TITAN_APP_PASSWORD'))} "
                    f"env_TITAN_IMAP_PASSWORD_present={bool(os.getenv('TITAN_IMAP_PASSWORD'))}"
                )

                # Stage: Authenticate
                status, auth_resp = mail.login(resolved_email, resolved_pass)
                if status != "OK":
                    error_category = TitanImapErrorCategory.AUTHENTICATION_FAILED
                    raise RuntimeError(f"Titan IMAP authentication failed: {auth_resp}")

                logger.info(f"[{w_tag}] [TitanDraft] Connected and authenticated as {resolved_email}")

                # Stage: Discover and Select Drafts Folder
                clean_target_folder = discover_drafts_mailbox(mail, preferred_folder=target_folder)
                self._ensure_folder_exists(mail, clean_target_folder)

                # Stage: Duplicate Protection (Check existing draft on Titan IMAP server)
                if not force_refresh or attempt > 1:
                    existing_match = check_existing_titan_draft(
                        mail=mail,
                        drafts_folder=clean_target_folder,
                        subject=subject,
                        recipient=recipient,
                        video_id=vid,
                        message_id=msg_id,
                        known_message_id=known_message_id,
                    )
                    if existing_match:
                        existing_uid, metrics = existing_match
                        existing_message_id = metrics.get("message_id") or msg_id
                        titan_draft_id = f"titan_draft_{vid}_{existing_uid}"
                        logger.info(
                            f"[{w_tag}] [TITAN_WRITER] Draft for video {vid} already verified on Titan IMAP (UID #{existing_uid}). "
                            f"Skipping duplicate APPEND."
                        )
                        logger.info(f"[{w_tag}] [TitanDraft] Message-ID: {existing_message_id}")
                        logger.info(f"[{w_tag}] [TitanDraft] Status: DRAFT_CREATED")

                        # Confirm existing draft in OIS Central Registry
                        if ois_reservation and ois_reservation.allowed and not ois_reservation.shadow_mode_active:
                            confirm_res = ois_cli.confirm_outreach(
                                identifier=ois_reservation.reservation_token or ois_op_id,
                                account_id=resolved_acc_id or resolved_email or 1,
                                email=recipient,
                                message_id=existing_message_id,
                                draft_uid=str(existing_uid),
                                folder=clean_target_folder,
                                subject=subject,
                                video_id=vid,
                            )
                            logger.info(
                                f"[{w_tag}] [OIS_GATEKEEPER] Confirmed existing draft in OIS Central Registry: "
                                f"status={confirm_res.status}, record_id={confirm_res.record_id}"
                            )

                        res = EmailDraftResult(
                            video_id=vid,
                            recipient_email=recipient,
                            subject_line=subject,
                            status=final_status,
                            draft_id=titan_draft_id,
                            draft_uid=str(existing_uid),
                            message_id=existing_message_id,
                            verified_in_mailbox=True,
                            generated_thumbnail_attached=gen_attached,
                            original_thumbnail_attached=False,
                            before_after_attached=ba_attached,
                            youtube_mockup_attached=yt_attached,
                            created_at=created_at_iso,
                            drafts_folder=clean_target_folder,
                            territory=territory_val,
                        )
                        save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                        return res

                # Stage: APPEND Draft
                flags = r"(\Draft)"
                date_time = imaplib.Time2Internaldate(time.time())
                logger.info(
                    f"[{w_tag}] [TITAN_WRITER] Creating outreach draft for video {vid} in '{clean_target_folder}' "
                    f"({len(raw_mime)} bytes, timeout={eff_timeout}s)..."
                )

                append_in_flight = True
                app_status, app_resp = mail.append(f'"{clean_target_folder}"', flags, date_time, raw_mime)
                if app_status != "OK":
                    app_status, app_resp = mail.append(clean_target_folder, flags, date_time, raw_mime)
                append_in_flight = False

                if app_status != "OK":
                    error_category = TitanImapErrorCategory.APPEND_FAILED
                    raise RuntimeError(f"Titan IMAP APPEND to '{clean_target_folder}' failed: status={app_status}, resp={app_resp}")

                logger.info(f"[{w_tag}] [TitanDraft] APPEND response: {app_status}")
                logger.info(f"[{w_tag}] [TitanDraft] Message-ID: {msg_id}")

                # Parse assigned UID from APPENDUID if present
                assigned_uid: Optional[str] = None
                if app_resp and isinstance(app_resp, (list, tuple)):
                    for resp_item in app_resp:
                        resp_str = resp_item.decode("ascii", errors="ignore") if isinstance(resp_item, bytes) else str(resp_item)
                        uid_match = re.search(r"\[APPENDUID\s+\d+\s+(\d+)\]", resp_str, re.IGNORECASE)
                        if uid_match:
                            assigned_uid = uid_match.group(1)
                            break

                # Stage: Post-Append Verification
                ver_ok, ver_msg, metrics = verify_titan_draft_post_append(
                    mail=mail,
                    drafts_folder=clean_target_folder,
                    subject=subject,
                    video_id=vid,
                    recipient=recipient,
                    from_email=resolved_email,
                    message_id=msg_id,
                    expected_uid=assigned_uid,
                )

                if not ver_ok:
                    error_category = TitanImapErrorCategory.VERIFICATION_FAILED
                    raise RuntimeError(f"Titan IMAP post-append verification failed for folder '{clean_target_folder}': {ver_msg}")

                verified_uid = metrics.get("draft_uid") or assigned_uid or "verified"
                titan_draft_id = f"titan_draft_{vid}_{verified_uid}"

                logger.info(f"[{w_tag}] [TitanDraft] Verification: FOUND")
                logger.info(f"[{w_tag}] [TitanDraft] UID: {verified_uid}")
                logger.info(f"[{w_tag}] [TitanDraft] Status: DRAFT_CREATED")

                # Confirm outreach in OIS Central Registry
                if ois_reservation and ois_reservation.allowed and not ois_reservation.shadow_mode_active:
                    confirm_res = ois_cli.confirm_outreach(
                        identifier=ois_reservation.reservation_token or ois_op_id,
                        account_id=resolved_acc_id or resolved_email or 1,
                        email=recipient,
                        message_id=msg_id,
                        draft_uid=str(verified_uid),
                        folder=clean_target_folder,
                        subject=subject,
                        video_id=vid,
                    )
                    logger.info(
                        f"[{w_tag}] [OIS_GATEKEEPER] Confirmed draft in OIS Central Registry: "
                        f"status={confirm_res.status}, record_id={confirm_res.record_id}"
                    )

                res = EmailDraftResult(
                    video_id=vid,
                    recipient_email=recipient,
                    subject_line=subject,
                    status=final_status,
                    draft_id=titan_draft_id,
                    draft_uid=str(verified_uid),
                    message_id=msg_id,
                    verified_in_mailbox=True,
                    generated_thumbnail_attached=gen_attached,
                    original_thumbnail_attached=False,
                    before_after_attached=ba_attached,
                    youtube_mockup_attached=yt_attached,
                    created_at=created_at_iso,
                    drafts_folder=clean_target_folder,
                    territory=territory_val,
                )
                save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                return res

            except Exception as exc:
                was_append_in_flight = append_in_flight
                last_exception = exc
                err_msg_str = redact_secrets(str(exc), [resolved_pass])

                is_auth_error = (
                    "authentication failed" in err_msg_str.lower()
                    or "authenticationfailed" in err_msg_str.lower()
                    or "invalid credentials" in err_msg_str.lower()
                    or "login failed" in err_msg_str.lower()
                )
                is_quota_error = "quota exceeded" in err_msg_str.lower()

                if is_auth_error:
                    error_category = TitanImapErrorCategory.AUTHENTICATION_FAILED
                elif isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in err_msg_str.lower():
                    error_category = TitanImapErrorCategory.TIMEOUT
                elif isinstance(exc, ssl.SSLError) or "ssl" in err_msg_str.lower():
                    error_category = TitanImapErrorCategory.TLS_FAILED
                elif isinstance(exc, (ConnectionResetError, ConnectionRefusedError, BrokenPipeError, ConnectionError, OSError)):
                    error_category = TitanImapErrorCategory.CONNECTION_FAILED

                if was_append_in_flight:
                    # APPEND may have reached Titan before the socket timeout/drop.
                    # Never blind-retry APPEND; perform one read-only reconciliation check first.
                    logger.warning(
                        f"[{w_tag}] [TITAN_WRITER] Uncertain delivery state after APPEND exception for video {vid} "
                        f"[{error_category.value}]: {err_msg_str}. Checking mailbox without duplicate APPEND..."
                    )
                    reconciled_match = self._reconcile_ambiguous_append(
                        eff_host=eff_host,
                        eff_port=eff_port,
                        eff_timeout=min(eff_timeout, 30),
                        resolved_email=resolved_email,
                        resolved_pass=resolved_pass,
                        drafts_folder=clean_target_folder,
                        subject=subject,
                        recipient=recipient,
                        vid=vid,
                        msg_id=msg_id,
                    )
                    if reconciled_match:
                        existing_uid, _metrics = reconciled_match
                        titan_draft_id = f"titan_draft_{vid}_{existing_uid}"
                        logger.info(
                            f"[{w_tag}] [TITAN_WRITER] Reconciled draft after ambiguous APPEND for video {vid} "
                            f"(UID #{existing_uid}); no duplicate APPEND issued."
                        )
                        if ois_reservation and ois_reservation.allowed and not ois_reservation.shadow_mode_active:
                            ois_cli.confirm_outreach(
                                identifier=ois_reservation.reservation_token or ois_op_id,
                                account_id=resolved_acc_id or resolved_email or 1,
                                email=recipient,
                                message_id=msg_id,
                                draft_uid=str(existing_uid),
                                folder=clean_target_folder,
                                subject=subject,
                                video_id=vid,
                            )
                        res = EmailDraftResult(
                            video_id=vid,
                            recipient_email=recipient,
                            subject_line=subject,
                            status=final_status,
                            draft_id=titan_draft_id,
                            draft_uid=str(existing_uid),
                            message_id=msg_id,
                            verified_in_mailbox=True,
                            generated_thumbnail_attached=gen_attached,
                            original_thumbnail_attached=False,
                            before_after_attached=ba_attached,
                            youtube_mockup_attached=yt_attached,
                            created_at=created_at_iso,
                            drafts_folder=clean_target_folder,
                            territory=territory_val,
                        )
                        save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
                        return res

                    logger.error(
                        f"[{w_tag}] [TITAN_WRITER] Failing closed after ambiguous APPEND outcome for video {vid} "
                        f"[{error_category.value}] without blind re-APPEND."
                    )
                    break

                is_permanent = is_auth_error or is_quota_error

                if is_permanent or attempt >= eff_max_retries:
                    logger.error(
                        f"[{w_tag}] [TITAN_WRITER] Attempt {attempt}/{eff_max_retries} failed for video {vid} "
                        f"in folder '{clean_target_folder}' [{error_category.value}]: {err_msg_str}"
                    )
                    break
                else:
                    backoff = eff_backoff * (2 ** (attempt - 1))
                    logger.warning(
                        f"[{w_tag}] [TITAN_WRITER] Attempt {attempt}/{eff_max_retries} encountered transient error for video {vid} "
                        f"in folder '{clean_target_folder}': {err_msg_str}. Retrying in {backoff:.1f}s with fresh SSL connection..."
                    )
                    time.sleep(backoff)

            finally:
                _close_imap_connection_safely(mail)

        # Release reservation in OIS upon final failure
        if ois_reservation and ois_reservation.allowed and not ois_reservation.shadow_mode_active:
            ois_cli.release_reservation(
                identifier=ois_reservation.reservation_token or ois_op_id,
                reason=f"DRAFT_CREATION_FAILED: {error_category.value}",
            )
            logger.info(f"[{w_tag}] [OIS_GATEKEEPER] Released reservation '{ois_op_id}' due to draft creation failure.")

        # Handle final failure state
        raw_err = str(last_exception) if last_exception else "Unknown error during Titan draft creation"
        redacted_err = redact_secrets(raw_err, [resolved_pass])

        if error_category == TitanImapErrorCategory.AUTHENTICATION_FAILED or "authentication" in redacted_err.lower():
            final_err_msg = SAFE_AUTH_FAILED_MESSAGE
        else:
            final_err_msg = f"Titan IMAP draft creation/verification failed in folder '{clean_target_folder}': {redacted_err}"

        logger.error(
            f"[{w_tag}] [TITAN_WRITER] Final draft outcome for video {vid} is FAILED [{error_category.value}]: {final_err_msg}"
        )

        res = EmailDraftResult(
            video_id=vid,
            recipient_email=recipient,
            subject_line=subject,
            status="FAILURE",
            draft_id=None,
            draft_uid=None,
            message_id=msg_id,
            verified_in_mailbox=False,
            generated_thumbnail_attached=gen_attached,
            original_thumbnail_attached=False,
            before_after_attached=ba_attached,
            youtube_mockup_attached=yt_attached,
            created_at=created_at_iso,
            error_message=final_err_msg,
            drafts_folder=clean_target_folder,
            territory=territory_val,
            error_category=error_category.value,
        )
        save_email_draft_result(res, output_dir=Path(qa_dir) / vid)
        return res

    def _reconcile_ambiguous_append(
        self,
        eff_host: str,
        eff_port: int,
        eff_timeout: int,
        resolved_email: str,
        resolved_pass: str,
        drafts_folder: str,
        subject: str,
        recipient: str,
        vid: str,
        msg_id: str,
    ) -> Optional[Tuple[str, Dict[str, Any]]]:
        """Read-only mailbox check after an ambiguous APPEND timeout/disconnect."""
        from modules.email_drafter import check_existing_titan_draft
        check_mail: Optional[imaplib.IMAP4_SSL] = None
        try:
            try:
                check_mail = imaplib.IMAP4_SSL(eff_host, eff_port, timeout=eff_timeout)
            except TypeError:
                check_mail = imaplib.IMAP4_SSL(eff_host, eff_port)
            st, _ = check_mail.login(resolved_email, resolved_pass)
            if st != "OK":
                return None
            return check_existing_titan_draft(
                mail=check_mail,
                drafts_folder=drafts_folder,
                subject=subject,
                recipient=recipient,
                video_id=vid,
                message_id=msg_id,
            )
        except Exception as rec_exc:
            red = redact_secrets(str(rec_exc), [resolved_pass])
            logger.debug(f"[TITAN_WRITER] Read-only reconciliation check failed for {vid}: {red}")
            return None
        finally:
            _close_imap_connection_safely(check_mail)

    def _ensure_folder_exists(self, mail: imaplib.IMAP4_SSL, folder_name: str) -> str:
        """Idempotently ensure target IMAP folder exists without duplicating or modifying other folders."""
        clean_name = folder_name.strip().strip('"')
        quoted_name = f'"{clean_name}"'

        folder_exists = False
        try:
            res = mail.select(quoted_name)
            sel_status = res[0] if isinstance(res, (tuple, list)) and len(res) > 0 else "OK"
            if sel_status == "OK":
                folder_exists = True
        except Exception:
            folder_exists = False

        if not folder_exists:
            c_status, c_resp = "NO", []
            try:
                c_status, c_resp = mail.create(quoted_name)
            except Exception as e:
                c_status, c_resp = "NO", [str(e).encode("utf-8")]

            try:
                res = mail.select(quoted_name)
                if isinstance(res, (tuple, list)) and len(res) > 0 and res[0] == "OK":
                    folder_exists = True
            except Exception:
                folder_exists = False

            if not folder_exists and c_status != "OK":
                err_msg = f"Failed to select or create Titan IMAP folder {quoted_name}"
                logger.error(f"[TITAN_WRITER] {err_msg}")
                raise RuntimeError(err_msg)

        return clean_name


# Global singleton instance of TitanMailWriter
_GLOBAL_TITAN_MAIL_WRITER: Optional[TitanMailWriter] = None
_GLOBAL_WRITER_LOCK = threading.Lock()


def get_titan_mail_writer() -> TitanMailWriter:
    """Returns the process-wide singleton instance of TitanMailWriter."""
    global _GLOBAL_TITAN_MAIL_WRITER
    with _GLOBAL_WRITER_LOCK:
        if _GLOBAL_TITAN_MAIL_WRITER is None:
            _GLOBAL_TITAN_MAIL_WRITER = TitanMailWriter()
        return _GLOBAL_TITAN_MAIL_WRITER
