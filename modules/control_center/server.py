"""
modules/control_center/server.py
================================
Lightweight, zero-external-dependency HTTP and SSE server for TAI Control Center.
Binds to 127.0.0.1:8765, serves REST API, SSE event streams, and the UI application.

Security Model & Threat Assumptions:
- Binds exclusively to loopback (127.0.0.1) for local single-operator workstation usage.
- Eliminates wildcard CORS (`Access-Control-Allow-Origin: *`); only explicit loopback
  Origin/Referer headers matching the active server port are accepted or echoed.
- Per-process CSPRNG bearer token (`CONTROL_CENTER_AUTH_TOKEN`) and CSRF token
  (`CONTROL_CENTER_CSRF_TOKEN`) are injected into the local UI SPA and delivered via
  `SameSite=Strict; HttpOnly` cookie (`tai_csrf`).
- State-changing HTTP requests (`POST`, `PUT`, `DELETE`) and sensitive `GET` routes require
  either a valid `X-TAI-Auth-Token` / `Authorization: Bearer` header or matching
  double-submit `tai_csrf` cookie + `X-CSRF-Token` header.
"""

from __future__ import annotations

import datetime
import hmac
import io
import json
import os
import queue
import secrets
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse
import uuid

from loguru import logger

from modules.control_center.event_manager import get_event_manager
from modules.control_center.module0b_handoff import configure_server_handoff
from modules.control_center.ui_assets import get_ui_html

# Keep one server instance when launched with python -m.
if __name__ == "__main__":
    sys.modules["modules.control_center.server"] = sys.modules[__name__]

CONTROL_CENTER_AUTH_TOKEN = secrets.token_urlsafe(32)
CONTROL_CENTER_CSRF_TOKEN = secrets.token_urlsafe(32)
SERVER_INSTANCE_ID = str(uuid.uuid4())
SERVER_PID = os.getpid()
SERVER_STARTED_AT = time.time()
SERVER_STARTED_ISO = datetime.datetime.now().isoformat()


def _is_trusted_origin(origin_or_referer: Optional[str], server_port: Optional[int] = None) -> bool:
    """Validates Origin/Referer strictly against explicit localhost Control Center origins and port."""
    if not origin_or_referer:
        return False
    try:
        parsed = urlparse(str(origin_or_referer).strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        if server_port is not None:
            effective_port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
            if int(effective_port) != int(server_port):
                return False
        return True
    except Exception:
        return False


def is_control_center_authorized(headers: Optional[Dict[str, str]], auth_token: str, csrf_token: str) -> bool:
    """
    Verifies Control Center request authorization:
    1. Explicit bearer / X-TAI-Auth-Token header matching per-process CSPRNG secret, OR
    2. Cookie-authenticated CSRF double-submit (tai_csrf cookie == X-CSRF-Token header == csrf_token).
    """
    if not headers or not isinstance(headers, dict):
        return False
    norm = {str(k).lower(): str(v).strip() for k, v in headers.items() if k is not None and v is not None}

    token_hdr = norm.get("x-tai-auth-token", "")
    if token_hdr and hmac.compare_digest(token_hdr, auth_token):
        return True

    auth_hdr = norm.get("authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        bearer_val = auth_hdr[7:].strip()
        if bearer_val and hmac.compare_digest(bearer_val, auth_token):
            return True

    csrf_hdr = norm.get("x-csrf-token", "")
    cookie_hdr = norm.get("cookie", "")
    if csrf_hdr and cookie_hdr and hmac.compare_digest(csrf_hdr, csrf_token):
        for part in cookie_hdr.split(";"):
            if "=" in part:
                ck, cv = part.strip().split("=", 1)
                if ck.strip() == "tai_csrf" and hmac.compare_digest(cv.strip(), csrf_token):
                    return True
    return False


def _get_prepared_html_bytes() -> bytes:
    html_content = get_ui_html()
    server_marker = (
        f'<script>\n'
        f'  window.__TAI_SERVER_INSTANCE__ = {{\n'
        f'    instance_id: "{SERVER_INSTANCE_ID}",\n'
        f'    pid: {SERVER_PID},\n'
        f'    started_at: {SERVER_STARTED_AT},\n'
        f'    started_iso: "{SERVER_STARTED_ISO}"\n'
        f'  }};\n'
        f'  window.__TAI_AUTH_TOKEN__ = {json.dumps(CONTROL_CENTER_AUTH_TOKEN)};\n'
        f'  window.__TAI_CSRF_TOKEN__ = {json.dumps(CONTROL_CENTER_CSRF_TOKEN)};\n'
        f'</script>\n'
    )
    if "<head>" in html_content:
        html_content = html_content.replace("<head>", f"<head>\n  {server_marker}", 1)
    else:
        html_content = server_marker + html_content
    return html_content.encode("utf-8")


_CACHED_HTML_BYTES: Optional[bytes] = None


def get_html_response_bytes() -> bytes:
    global _CACHED_HTML_BYTES
    if _CACHED_HTML_BYTES is None:
        _CACHED_HTML_BYTES = _get_prepared_html_bytes()
    return _CACHED_HTML_BYTES


_GLOBAL_ROUTER: Optional[Any] = None
_ROUTER_LOCK = threading.Lock()


def get_shared_api_router() -> Any:
    global _GLOBAL_ROUTER
    with _ROUTER_LOCK:
        if _GLOBAL_ROUTER is None:
            from modules.control_center.api_routes import ApiRouter
            from modules.control_center.readiness_checkpoints import get_readiness_checkpoint_manager
            from modules.control_center.readiness_manager import get_readiness_manager

            readiness_mgr = get_readiness_manager(server_instance_id=SERVER_INSTANCE_ID)
            _GLOBAL_ROUTER = ApiRouter(
                readiness_mgr=readiness_mgr,
                checkpoint_mgr=get_readiness_checkpoint_manager(),
                auth_token=CONTROL_CENTER_AUTH_TOKEN,
                csrf_token=CONTROL_CENTER_CSRF_TOKEN,
                require_auth=True,
            )
        return _GLOBAL_ROUTER


_BRANDING_PATHS = frozenset(("/api/branding/logo", "/assets/logo.png", "/api/assets/logo.png", "/favicon.ico"))
_READINESS_PATHS = frozenset(("/api/readiness", "/api/auth/readiness", "/api/readiness/status"))


def read_branding_logo() -> Tuple[int, str, bytes]:
    logo_path = Path(__file__).resolve().parents[2] / "data" / "assets" / "logo.png"
    if logo_path.is_file():
        return 200, "image/png", logo_path.read_bytes()
    return 404, "application/json", b'{"error":"Logo asset not found"}'


def _read_first_screen_data(path: str) -> Optional[Tuple[int, str, bytes]]:
    # These local GETs can respond before the pipeline router finishes initializing.
    if path == "/api/launcher/pipeline-ready":
        return 200, "application/json", json.dumps({"ready": _GLOBAL_ROUTER is not None}).encode("utf-8")
    if path in _BRANDING_PATHS:
        return read_branding_logo()
    if path in _READINESS_PATHS:
        from modules.control_center.readiness_manager import get_readiness_manager

        manager = get_readiness_manager(server_instance_id=SERVER_INSTANCE_ID)
        return 200, "application/json", json.dumps(manager.get_readiness_summary(), default=str).encode("utf-8")
    if path == "/api/titan/senders":
        from modules.titan_account_manager import get_titan_account_manager

        manager = get_titan_account_manager()
        selected = manager.get_selected_sender_account()
        accounts = [
            {
                "email": account.email,
                "display_name": account.display_name,
                "status": account.status.value,
                "enabled": account.enabled,
                "is_usable": account.is_usable,
                "last_verification_result": account.metadata.get("last_verification_result") or account.metadata.get("last_error"),
            }
            for account in manager.list_accounts()
        ]
        payload = {"accounts": accounts, "selected_sender": selected.email if selected else None}
        return 200, "application/json", json.dumps(payload).encode("utf-8")
    return None


def _verify_titan_sender_during_startup(body: bytes, headers: Dict[str, str]) -> Tuple[int, str, bytes]:
    def error(code: int, message: str) -> Tuple[int, str, bytes]:
        return code, "application/json", json.dumps({"success": False, "error": message}).encode("utf-8")

    if not is_control_center_authorized(headers, CONTROL_CENTER_AUTH_TOKEN, CONTROL_CENTER_CSRF_TOKEN):
        return error(401, "Unauthorized: valid Control Center authentication token required.")
    try:
        payload = json.loads(body.decode("utf-8").strip() or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return error(400, "Invalid JSON request body.")
    if not isinstance(payload, dict):
        return error(400, "Invalid request payload: JSON object expected.")

    from modules.control_center.titan_sender_verification import verify_titan_sender
    from modules.titan_account_manager import get_titan_account_manager

    return verify_titan_sender(payload, get_titan_account_manager(), get_event_manager())


class ControlCenterHTTPHandler(BaseHTTPRequestHandler):
    """Handles REST endpoints, static SPA delivery, and SSE event streaming."""

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy standard HTTP access logs
        pass

    def _get_server_port(self) -> Optional[int]:
        try:
            return int(self.server.server_address[1])
        except Exception:
            return None

    def _validate_request_origin(self, state_changing: bool = False) -> Tuple[bool, Optional[str]]:
        """
        Rejects untrusted cross-origin requests (eliminates wildcard CORS exposure).
        Returns (allowed, trusted_origin_to_echo_or_None).
        """
        port = self._get_server_port()
        origin = self.headers.get("Origin")
        if origin is not None:
            if _is_trusted_origin(origin, server_port=port):
                return True, origin.strip()
            return False, None
        if state_changing:
            referer = self.headers.get("Referer")
            if referer is not None and not _is_trusted_origin(referer, server_port=port):
                return False, None
        return True, None

    def _send_security_and_cors_headers(self, trusted_origin: Optional[str]) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if trusted_origin:
            self.send_header("Access-Control-Allow-Origin", trusted_origin)
            self.send_header("Vary", "Origin")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        clean_path = parsed.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        origin_ok, trusted_origin = self._validate_request_origin(state_changing=False)
        if not origin_ok:
            err_body = json.dumps({"success": False, "error": "Forbidden: untrusted Origin"}).encode("utf-8")
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err_body)))
            self.end_headers()
            self.wfile.write(err_body)
            return

        # 1. Root / UI SPA Serving
        if clean_path in ("/", "/index.html", "/ui", "/dashboard"):
            html_bytes = get_html_response_bytes()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Set-Cookie", f"tai_csrf={CONTROL_CENTER_CSRF_TOKEN}; SameSite=Strict; HttpOnly; Path=/")
                self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.send_header("Expires", "0")
                self._send_security_and_cors_headers(trusted_origin)
                self.end_headers()
                self.wfile.write(html_bytes)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            return

        if clean_path == "/api/launcher/ready":
            # The launcher can open the shell as soon as HTTP can serve it.
            body = json.dumps({
                "server_instance_id": SERVER_INSTANCE_ID,
                "server_pid": SERVER_PID,
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_and_cors_headers(trusted_origin)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            return

        # 2. Server-Sent Events (SSE) Stream: /api/events
        if clean_path == "/api/events":
            self._handle_sse_stream(trusted_origin=trusted_origin)
            return

        # 3. REST API Dispatch
        logger.debug(f"[HTTP] GET {clean_path}")
        extra_headers: Dict[str, str] = {}
        try:
            first_screen = _read_first_screen_data(clean_path)
            if first_screen is not None:
                code, content_type, body = first_screen
            else:
                router = get_shared_api_router()
                if hasattr(router, "handle_get_with_headers"):
                    code, content_type, body, extra_headers = router.handle_get_with_headers(clean_path, query, headers=dict(self.headers))
                else:
                    code, content_type, body = router.handle_get(clean_path, query, headers=dict(self.headers))
            logger.debug(f"[HTTP] GET {clean_path} -> {code}")
        except Exception as exc:
            logger.error(f"[CONTROL_CENTER] Handler error on GET {clean_path}: {exc}")
            code = 500
            content_type = "application/json"
            body = json.dumps({"error": str(exc), "path": clean_path}).encode("utf-8")

        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for hk, hv in (extra_headers or {}).items():
                self.send_header(str(hk), str(hv))
            self._send_security_and_cors_headers(trusted_origin)
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        clean_path = parsed.path.rstrip("/") or "/"

        origin_ok, trusted_origin = self._validate_request_origin(state_changing=True)
        if not origin_ok:
            err_body = json.dumps({"success": False, "error": "Forbidden: untrusted cross-origin request"}).encode("utf-8")
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err_body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(err_body)
            self.close_connection = True
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else b"{}"

        try:
            headers = dict(self.headers)
            if clean_path == "/api/titan/verify-sender" and _GLOBAL_ROUTER is None:
                code, content_type, resp_body = _verify_titan_sender_during_startup(body, headers)
            else:
                router = get_shared_api_router()
                code, content_type, resp_body = router.handle_post(clean_path, body, headers=headers)
        except Exception as exc:
            logger.error(f"[CONTROL_CENTER] Handler error on POST {clean_path}: {exc}")
            code = 500
            content_type = "application/json"
            resp_body = json.dumps({"error": str(exc), "path": clean_path}).encode("utf-8")

        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(resp_body)))
            self._send_security_and_cors_headers(trusted_origin)
            self.end_headers()
            self.wfile.write(resp_body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def do_PUT(self) -> None:
        self.do_POST()

    def do_DELETE(self) -> None:
        self.do_POST()

    def do_OPTIONS(self) -> None:
        origin_ok, trusted_origin = self._validate_request_origin(state_changing=True)
        if not origin_ok or not trusted_origin:
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            return
        self.send_response(200)
        self._send_security_and_cors_headers(trusted_origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-TAI-Auth-Token, Authorization, X-CSRF-Token")
        self.end_headers()

    def _handle_sse_stream(self, trusted_origin: Optional[str] = None) -> None:
        """Stream real-time pipeline events to the UI using text/event-stream."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self._send_security_and_cors_headers(trusted_origin)
        self.end_headers()

        event_queue: queue.Queue = queue.Queue(maxsize=100)
        event_mgr = get_event_manager()

        def _listener(ev: Dict[str, Any]) -> None:
            try:
                event_queue.put_nowait(ev)
            except queue.Full:
                pass

        event_mgr.subscribe(_listener)

        # Initial keepalive and greeting
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()

            while True:
                try:
                    ev = event_queue.get(timeout=2.0)
                    line = f"data: {json.dumps(ev)}\n\n".encode("utf-8")
                    self.wfile.write(line)
                    self.wfile.flush()
                except queue.Empty:
                    # Keep-alive heartbeat ping
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            event_mgr.unsubscribe(_listener)


class RobustThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer that cleanly handles abrupt client disconnections on Windows."""
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        import sys
        exc_type, exc_val, exc_tb = sys.exc_info()
        if exc_type in (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, OSError):
            return
        super().handle_error(request, client_address)


class ControlCenterServer:
    """Manages the lifecycle of the TAI Control Center HTTP server."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.httpd: Optional[RobustThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        try:
            from modules.control_center.process_roles import ProcessRole, set_process_role
            set_process_role(ProcessRole.CONTROL_CENTER_SERVER)
        except Exception:
            pass

    def is_port_in_use(self) -> bool:
        """Check if port is already bound by another process or existing instance."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            res = sock.connect_ex((self.host, self.port))
            return res == 0
        finally:
            sock.close()

    def start(self, block: bool = False) -> bool:
        """Start the Control Center server."""
        try:
            from modules.control_center.process_roles import ProcessRole, set_process_role
            set_process_role(ProcessRole.CONTROL_CENTER_SERVER)
        except Exception:
            pass
        if self.httpd is not None and self._thread is not None and self._thread.is_alive():
            return True
        try:
            self.httpd = RobustThreadingHTTPServer((self.host, self.port), ControlCenterHTTPHandler)
            if self.httpd.server_address[0] == "127.0.0.1":
                configure_server_handoff(self.httpd.server_port)
            logger.info(f"[CONTROL_CENTER] Server listening on http://{self.host}:{self.port}")

            threading.Thread(
                target=self._start_background_services, name="TAI-Startup", daemon=True,
            ).start()

            if block:
                try:
                    self.httpd.serve_forever()
                except (KeyboardInterrupt, SystemExit):
                    pass
                finally:
                    self.stop()
            else:
                self._thread = threading.Thread(
                    target=self.httpd.serve_forever, daemon=True, name="TAI-HTTPServer"
                )
                self._thread.start()
            return True
        except Exception as exc:
            if self.is_port_in_use():
                logger.info(f"[CONTROL_CENTER] Server already active on http://{self.host}:{self.port}")
                try:
                    from modules.control_center.readiness_manager import get_readiness_manager
                    get_readiness_manager().start_background_monitor()
                except Exception:
                    pass
                if block:
                    while not self._stop_event.is_set():
                        time.sleep(1)
                return True
            logger.error(f"[CONTROL_CENTER] Failed to bind server: {exc}")
            return False

    def _start_background_services(self) -> None:
        try:
            from modules.control_center.readiness_manager import _log_forensic, get_readiness_manager
            _log_forensic(
                "SERVER_START",
                server_instance_id=SERVER_INSTANCE_ID,
                is_checking=True,
                progress_completed=0,
                progress_total=6,
                overall_state="CHECKING",
            )
            readiness_mgr = get_readiness_manager(server_instance_id=SERVER_INSTANCE_ID)
            if not self._stop_event.is_set():
                readiness_mgr.start_background_monitor()
        except Exception as r_err:
            logger.warning(f"[CONTROL_CENTER] Readiness manager monitor start note: {r_err}")

        try:
            from modules.runtime_cleanup import start_background_startup_cleanup
            start_background_startup_cleanup()
        except Exception as c_err:
            logger.warning(f"[CONTROL_CENTER] Startup cleanup note: {c_err}")

        try:
            from modules.control_center.service_health import ServiceHealthChecker
            ServiceHealthChecker.trigger_background_check()
        except Exception as s_err:
            logger.debug(f"[CONTROL_CENTER] Service health background check note: {s_err}")

        if not self._stop_event.is_set():
            try:
                get_shared_api_router()
            except Exception:
                logger.exception("[CONTROL_CENTER] Pipeline startup failed")

    def stop(self) -> None:
        """Shut down HTTP server cleanly."""
        self._stop_event.set()
        try:
            from modules.control_center.readiness_manager import get_readiness_manager
            get_readiness_manager().stop_background_monitor()
        except Exception:
            pass
        if self.httpd:
            configure_server_handoff(None)
            try:
                # Use a separate thread to invoke shutdown() so we never deadlock
                # if stop() is initiated from within an HTTP handler thread.
                shut_thread = threading.Thread(target=self.httpd.shutdown, daemon=True, name="HTTP-Shutdown")
                shut_thread.start()
                shut_thread.join(timeout=2.0)
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
            self._thread = None


# Global singleton instance
_GLOBAL_SERVER: Optional[ControlCenterServer] = None
_SERVER_LOCK = threading.Lock()


def get_control_center_server(host: str = "127.0.0.1", port: int = 8765) -> ControlCenterServer:
    global _GLOBAL_SERVER
    with _SERVER_LOCK:
        if _GLOBAL_SERVER is None:
            _GLOBAL_SERVER = ControlCenterServer(host=host, port=port)
        return _GLOBAL_SERVER


if __name__ == "__main__":
    import traceback
    from pathlib import Path

    _srv_root = Path(__file__).resolve().parent.parent.parent
    _srv_log = _srv_root / "logs" / "launcher.log"
    try:
        _srv_log.parent.mkdir(parents=True, exist_ok=True)
        logger.add(
            str(_srv_log),
            rotation="10 MB",
            retention="7 days",
            level="DEBUG",
            encoding="utf-8",
            enqueue=False,
        )
    except Exception:
        pass

    port = 8765
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            pass
    server = get_control_center_server(host="127.0.0.1", port=port)
    print(f"[CONTROL_CENTER] Starting server on http://127.0.0.1:{port}")
    exit_code = 0
    try:
        started = server.start(block=True)
        if not started and not server._stop_event.is_set():
            logger.error(f"[CONTROL_CENTER] Server failed to start on http://127.0.0.1:{port}")
            print(f"[CONTROL_CENTER] ERROR: Server failed to start on http://127.0.0.1:{port}", file=sys.stderr)
            exit_code = 1
    except KeyboardInterrupt:
        print("[CONTROL_CENTER] Server stopped by user.")
    except Exception as exc:
        tb = traceback.format_exc()
        logger.error(f"[CONTROL_CENTER] Fatal server exception: {exc}\n{tb}")
        print(f"[CONTROL_CENTER] Fatal server exception: {exc}\n{tb}", file=sys.stderr)
        exit_code = 1
    finally:
        server.stop()
    sys.exit(exit_code)


