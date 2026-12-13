"""
modules/worker_portal/config.py
===============================
Production Configuration Manager for AI Thumbnail Studio Worker Portal.
Encapsulates environment-driven configuration with strict secret externalization.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional
from pydantic import BaseModel, Field


class PortalConfig(BaseModel):
    """Production runtime configuration for Worker Portal."""

    env: str = Field(default="production", description="Environment mode: production, staging, development, testing")
    host: str = Field(default="127.0.0.1", description="Bind host address")
    port: int = Field(default=8000, description="Bind port number")
    db_path: Path = Field(default=Path("data/worker_portal.db"), description="Path to durable SQLite database")
    root_dir: Path = Field(default=Path("."), description="Application root directory for resolving safe artifacts")
    session_ttl_hours: int = Field(default=24, description="Session token time-to-live in hours")
    secret_key: Optional[str] = Field(default=None, description="External secret key for session HMAC / signing")
    allowed_origins: List[str] = Field(default_factory=lambda: ["*"], description="Allowed CORS origins")
    log_level: str = Field(default="INFO", description="Logging verbosity level")

    @classmethod
    def from_env(cls) -> "PortalConfig":
        """Load configuration strictly from environment variables with safe defaults."""
        raw_env = os.getenv("PORTAL_ENV", "production").lower()
        host = os.getenv("PORTAL_HOST", "127.0.0.1")
        port = int(os.getenv("PORTAL_PORT", "8000"))
        db_path_str = os.getenv("PORTAL_DB_PATH", "data/worker_portal.db")
        root_dir_str = os.getenv("PORTAL_ROOT_DIR", ".")
        session_ttl = int(os.getenv("PORTAL_SESSION_TTL_HOURS", "24"))
        secret_key = os.getenv("PORTAL_SECRET_KEY", None)
        log_level = os.getenv("PORTAL_LOG_LEVEL", "INFO").upper()

        raw_origins = os.getenv("PORTAL_ALLOWED_ORIGINS", "*")
        allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip()]

        return cls(
            env=raw_env,
            host=host,
            port=port,
            db_path=Path(db_path_str),
            root_dir=Path(root_dir_str),
            session_ttl_hours=session_ttl,
            secret_key=secret_key,
            allowed_origins=allowed_origins,
            log_level=log_level,
        )

    def is_production(self) -> bool:
        """Return True if running in production mode."""
        return self.env.lower() == "production"
