"""Shared live Titan mailbox verification for the Control Center."""

from datetime import datetime, timezone
import json
import time

from loguru import logger

from modules.control_center.event_manager import EventType
from modules.generation_canary_policy import CanaryModeViolationError


def verify_titan_sender(payload, manager, event_manager):
    corr_id = str(payload.get("correlation_id") or f"corr_verify_{int(time.time()*1000)}").strip()
    sender_id = payload.get("sender") or payload.get("account_id") or payload.get("email") or payload.get("id")
    if not sender_id or not str(sender_id).strip():
        return 400, "application/json", json.dumps({
            "success": False,
            "verified": False,
            "correlation_id": corr_id,
            "error": "Missing sender email or account_id in verification payload."
        }).encode("utf-8")
    clean_id = str(sender_id).strip()
    acc = manager.get_account(clean_id)
    if not acc:
        return 400, "application/json", json.dumps({
            "success": False,
            "verified": False,
            "correlation_id": corr_id,
            "error": f"Titan sender '{clean_id}' is not a registered Titan account."
        }).encode("utf-8")
    if not acc.enabled:
        return 400, "application/json", json.dumps({
            "success": False,
            "verified": False,
            "correlation_id": corr_id,
            "error": f"Selected Titan account '{clean_id}' is disabled."
        }).encode("utf-8")
    t_req_start = time.time()
    try:
        logger.info(f"[API][{corr_id}] Titan sender verification started for '{clean_id}' (Account ID: {acc.id}) at {datetime.now(timezone.utc).isoformat()}")
        timeout_val = int(payload.get("timeout", 12))
        ok, status, msg = manager.test_account(acc.id, timeout=timeout_val, correlation_id=corr_id)
        dur_ms = int((time.time() - t_req_start) * 1000)
        st_val = status.value if hasattr(status, "value") else str(status)
        logger.info(f"[API][{corr_id}] Titan sender verification completed for '{clean_id}' in {dur_ms}ms: verified={ok}, status={st_val}, msg={msg}")
        safe_acc = {
            "id": acc.id,
            "email": acc.email,
            "display_name": acc.display_name,
            "status": st_val,
            "enabled": acc.enabled,
            "is_usable": acc.is_usable,
            "last_verified_at": acc.last_verified_at,
            "last_verification_result": acc.metadata.get("last_verification_result") or msg,
        }
        # If this was selected sender, emit update event
        selected = manager.get_selected_sender_account()
        if selected and selected.id == acc.id:
            event_manager.publish(
                event_type=EventType.TITAN_SENDER_CHANGED,
                metadata={"sender": safe_acc, "sender_email": acc.email, "verified": ok, "correlation_id": corr_id},
            )
        return 200, "application/json", json.dumps({
            "success": ok,
            "verified": ok,
            "sender": acc.email,
            "account_id": acc.id,
            "status": st_val,
            "message": msg,
            "error": None if ok else msg,
            "duration_ms": dur_ms,
            "correlation_id": corr_id,
            "account": safe_acc,
        }).encode("utf-8")
    except CanaryModeViolationError as exc:
        return 403, "application/json", json.dumps({
            "success": False,
            "verified": False,
            "correlation_id": corr_id,
            "error": exc.reason,
        }).encode("utf-8")
    except Exception as exc:
        dur_ms = int((time.time() - t_req_start) * 1000)
        logger.error(f"[API][{corr_id}] Titan verification exception for '{clean_id}' after {dur_ms}ms: {exc}")
        return 500, "application/json", json.dumps({
            "success": False,
            "verified": False,
            "correlation_id": corr_id,
            "duration_ms": dur_ms,
            "error": f"Verification exception for '{clean_id}': {exc}"
        }).encode("utf-8")
