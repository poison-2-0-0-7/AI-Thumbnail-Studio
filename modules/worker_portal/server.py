"""
modules/worker_portal/server.py
===============================
HTTP Server runner for the AI Thumbnail Studio Worker Portal.
Zero-dependency lightweight WSGI server implementation using standard library wsgiref.
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Optional
from wsgiref.simple_server import WSGIServer, make_server

from loguru import logger

from modules.worker_portal.api import WorkerPortalAPI
from modules.worker_portal.artifact_service import ArtifactService
from modules.worker_portal.config import PortalConfig
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.service import WorkerPortalService


def create_portal_app(
    db_path: Optional[Path] = None,
    root_dir: Optional[Path] = None,
    config: Optional[PortalConfig] = None,
) -> WorkerPortalAPI:
    """Instantiate a fully configured WorkerPortalAPI application."""
    cfg = config or PortalConfig.from_env()
    effective_db_path = db_path or cfg.db_path
    effective_root_dir = root_dir or cfg.root_dir

    db = WorkerPortalDB(db_path=effective_db_path)
    art_svc = ArtifactService(db=db, root_dir=effective_root_dir)
    service = WorkerPortalService(db=db, artifact_service=art_svc)
    return WorkerPortalAPI(service=service, config=cfg)


def run_portal_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: Optional[Path] = None,
    root_dir: Optional[Path] = None,
    block: bool = True,
) -> WSGIServer:
    """
    Start the Worker Portal HTTP Server.
    If block=False, runs in a background daemon thread and returns the server instance.
    """
    app = create_portal_app(db_path=db_path, root_dir=root_dir)
    httpd = make_server(host, port, app)
    logger.info(f"Worker Portal Server listening on http://{host}:{port}")

    if block:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            logger.info("Stopping Worker Portal Server...")
            httpd.shutdown()
    else:
        server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        server_thread.start()

    return httpd
