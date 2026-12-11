"""Authenticated selection handoff between the server and its Module 0B child."""

from __future__ import annotations

import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
import secrets
from typing import Mapping

from loguru import logger

_PORT_ENV = "TAI_MODULE0B_HANDOFF_PORT"
_TOKEN_ENV = "TAI_MODULE0B_HANDOFF_TOKEN"
_TOKEN_HEADER = "X-TAI-Module0B-Token"
_PATHS = frozenset({"/api/queue/select", "/api/queue/deselect"})
_server_handoff: tuple[int, str] | None = None
_child_handoff: tuple[int, str] | None = None


def configure_server_handoff(port: int | None) -> None:
    global _server_handoff
    _server_handoff = (port, secrets.token_urlsafe(32)) if port is not None else None


def set_module0b_child_environment(env: dict[str, str]) -> None:
    env.pop(_PORT_ENV, None)
    env.pop(_TOKEN_ENV, None)
    handoff = _server_handoff
    if handoff is not None:
        port, token = handoff
        env.update({_PORT_ENV: str(port), _TOKEN_ENV: token})


def take_module0b_child_environment() -> None:
    """Consume the credential before starting Playwright or Chrome subprocesses."""
    global _child_handoff
    _child_handoff = None
    port_text = os.environ.pop(_PORT_ENV, "")
    token = os.environ.pop(_TOKEN_ENV, "")
    if token and port_text.isascii() and port_text.isdecimal():
        port = int(port_text)
        if 1 <= port <= 65535:
            _child_handoff = (port, token)


def authorize_module0b_handoff(path: str, headers: Mapping[str, str] | None) -> bool:
    handoff = _server_handoff
    if handoff is None or path not in _PATHS or not headers:
        return False
    expected = handoff[1].encode("ascii")
    return any(
        key.lower() == _TOKEN_HEADER.lower() and hmac.compare_digest(value.encode("utf-8"), expected)
        for key, value in headers.items()
    )


def post_module0b_handoff(path: str, payload: dict) -> bool | None:
    handoff = _child_handoff
    if path not in _PATHS:
        return False
    if handoff is None:
        return None
    port, token = handoff
    connection = HTTPConnection("127.0.0.1", port, timeout=1.0)
    try:
        connection.request(
            "POST", path, body=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", _TOKEN_HEADER: token},
        )
        with connection.getresponse() as response:
            if response.status != 200:
                logger.debug(f"[MODULE_0B][HANDOFF] {path} returned HTTP {response.status}.")
                return False
            result = json.loads(response.read(65536))
            return isinstance(result, dict) and result.get("success") is True
    except (OSError, HTTPException, ValueError) as exc:
        logger.debug(f"[MODULE_0B][HANDOFF] {path} could not be acknowledged ({type(exc).__name__}).")
        return False
    finally:
        connection.close()
