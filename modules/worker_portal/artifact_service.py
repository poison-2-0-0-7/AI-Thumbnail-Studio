"""
modules/worker_portal/artifact_service.py
=========================================
Secure Artifact Access and Path Traversal Protection Service.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

from modules.worker_portal.domain import (
    ArtifactDescriptor,
    ArtifactType,
    Worker,
)
from modules.worker_portal.persistence import WorkerPortalDB
from modules.worker_portal.rbac import Permission, RBACManager


class ArtifactNotFoundError(Exception):
    """Raised when an artifact cannot be located on disk or in the registry."""

    pass


class PathTraversalSecurityError(Exception):
    """Raised when an artifact path attempts to escape the root boundary."""

    pass


class ArtifactService:
    """Provides secure, authorized resolution of visual and metadata artifacts."""

    def __init__(self, db: WorkerPortalDB, root_dir: Optional[Path] = None) -> None:
        self.db = db
        self.root_dir = (root_dir or Path(__file__).resolve().parent.parent.parent).resolve()

    def resolve_artifact(self, worker: Worker, artifact_id: str) -> Tuple[Path, str]:
        """
        Authorize worker and resolve physical filesystem path for an artifact.
        Guarantees path traversal protection and returns (Path, mime_type).
        """
        RBACManager.verify_permission(worker, Permission.ARTIFACT_VIEW)

        art = self.db.get_artifact(artifact_id)
        if not art:
            raise ArtifactNotFoundError(f"Artifact not found in registry: {artifact_id}")

        raw_path = art.relative_path.replace("\\", "/").strip()
        if ".." in raw_path or raw_path.startswith("/") or ":" in raw_path:
            raise PathTraversalSecurityError(f"Illegal path traversal sequence detected: {raw_path}")

        resolved_path = (self.root_dir / raw_path).resolve()

        # Enforce boundary anchoring inside root_dir
        if not str(resolved_path).startswith(str(self.root_dir)):
            raise PathTraversalSecurityError(f"Path escapes root directory boundary: {resolved_path}")

        if not resolved_path.exists() or not resolved_path.is_file():
            raise ArtifactNotFoundError(f"Artifact file missing from disk: {raw_path}")

        return resolved_path, art.mime_type

    def register_pipeline_artifacts(
        self,
        job_id: str,
        video_id: str,
    ) -> list[ArtifactDescriptor]:
        """
        Inspect standard pipeline output locations on disk and register existing artifacts.
        """
        registered = []
        # 1. Source Thumbnail
        for ext in [".jpg", ".png", ".jpeg"]:
            rel = f"data/thumbnails/{video_id}{ext}"
            p = self.root_dir / rel
            if p.exists() and p.is_file():
                registered.append(
                    self.db.register_artifact(
                        job_id=job_id,
                        artifact_type=ArtifactType.SOURCE_THUMBNAIL,
                        relative_path=rel,
                        file_size_bytes=p.stat().st_size,
                        mime_type="image/jpeg" if ext == ".jpg" else "image/png",
                    )
                )
                break

        # 2. Generated Redesigned Thumbnail
        for ext in [".png", ".jpg"]:
            rel = f"data/generated_thumbnails/{video_id}{ext}"
            p = self.root_dir / rel
            if p.exists() and p.is_file():
                registered.append(
                    self.db.register_artifact(
                        job_id=job_id,
                        artifact_type=ArtifactType.GENERATED_THUMBNAIL,
                        relative_path=rel,
                        file_size_bytes=p.stat().st_size,
                        mime_type="image/png",
                    )
                )
                break

        # 3. Before/After Composite
        rel_ba = f"data/qa/{video_id}/{video_id}_before_after.png"
        p_ba = self.root_dir / rel_ba
        if p_ba.exists() and p_ba.is_file():
            registered.append(
                self.db.register_artifact(
                    job_id=job_id,
                    artifact_type=ArtifactType.BEFORE_AFTER_COMPOSITE,
                    relative_path=rel_ba,
                    file_size_bytes=p_ba.stat().st_size,
                    mime_type="image/png",
                )
            )

        # 4. YouTube Mockup
        rel_yt = f"data/qa/{video_id}/{video_id}_youtube_mockup.png"
        p_yt = self.root_dir / rel_yt
        if p_yt.exists() and p_yt.is_file():
            registered.append(
                self.db.register_artifact(
                    job_id=job_id,
                    artifact_type=ArtifactType.YOUTUBE_MOCKUP,
                    relative_path=rel_yt,
                    file_size_bytes=p_yt.stat().st_size,
                    mime_type="image/png",
                )
            )

        return registered
