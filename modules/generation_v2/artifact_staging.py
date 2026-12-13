"""
modules/generation_v2/artifact_staging.py
=========================================

Phase 2 Atomic Artifact Staging & Windows Safe Replacement Subsystem.
Strictly implements Revision 4.5 Section 14.2 Milestone 2 specifications:
- Dedicated staging directory layout: data/staging/temp/ and data/staging/canonical/
- Windows-safe atomic replacement via Win32 MoveFileExW with MOVEFILE_REPLACE_EXISTING
- File-lock retry policy with bounded exponential backoff for transient Windows errors
- Fail-closed error handling preserving existing canonical artifacts on failure
- Torn temporary staging cleanup strictly restricted to temp/ (canonical/ is never modified)
- Pre-promotion and post-promotion cryptographic SHA-256 integrity validation
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from loguru import logger
from PIL import Image

# -----------------------------------------------------------------------------
# Win32 Constants & Type Definitions
# -----------------------------------------------------------------------------
MOVEFILE_REPLACE_EXISTING = 0x00000001
MOVEFILE_COPY_ALLOWED = 0x00000002
MOVEFILE_DELAY_UNTIL_REBOOT = 0x00000004
MOVEFILE_WRITE_THROUGH = 0x00000008

# Win32 Error Codes
ERROR_SUCCESS = 0
ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33
ERROR_ALREADY_EXISTS = 183

# Transient Windows file-lock conflict error codes eligible for bounded retry
TRANSIENT_LOCK_ERRORS: Set[int] = {
    ERROR_ACCESS_DENIED,
    ERROR_SHARING_VIOLATION,
    ERROR_LOCK_VIOLATION,
}

# Image validation defaults
DEFAULT_MIN_IMAGE_BYTES = 1024
DEFAULT_MIN_WIDTH = 64
DEFAULT_MIN_HEIGHT = 64

# Target aspect ratio policy: 16:9 ±1% tolerance
TARGET_ASPECT_RATIO = 16.0 / 9.0
DEFAULT_ASPECT_RATIO_TOLERANCE = 0.01  # ±1.0% tolerance


class ImageValidationMetadata(tuple):
    """
    Subclass of tuple (file_size, sha256) providing backwards compatibility
    with 2-element tuple unpacking while exposing image dimension and aspect ratio metadata.
    """
    def __new__(
        cls,
        file_size: int,
        sha256: str,
        width: int,
        height: int,
        aspect_ratio: float,
    ):
        instance = super().__new__(cls, (file_size, sha256))
        instance.file_size = file_size
        instance.sha256 = sha256
        instance.width = width
        instance.height = height
        instance.aspect_ratio = aspect_ratio
        return instance


# -----------------------------------------------------------------------------
# Exceptions & Data Structures
# -----------------------------------------------------------------------------
class ArtifactStagingError(Exception):
    """Base exception for artifact staging operations."""
    pass


class InvalidArtifactError(ArtifactStagingError):
    """Raised when an artifact fails image integrity or format verification."""
    pass


class StagingLockConflictError(ArtifactStagingError):
    """Raised when Windows file-lock conflicts exhaust all retry attempts."""
    pass


class StagingAtomicReplaceError(ArtifactStagingError):
    """Raised when Win32 MoveFileExW fails with a non-retryable error."""
    pass


class ArtifactConflictError(ArtifactStagingError):
    """Raised when canonical artifact already exists with differing checksum and replacement is disallowed."""
    pass


class IntegrityVerificationError(ArtifactStagingError):
    """Raised when post-promotion SHA-256 verification does not match pre-promotion checksum."""
    pass


@dataclass(frozen=True)
class StagedArtifact:
    """Represents a successfully promoted canonical artifact."""
    canonical_path: Path
    file_size_bytes: int
    sha256_checksum: str
    was_replaced: bool = False
    is_idempotent: bool = False
    width: Optional[int] = None
    height: Optional[int] = None
    aspect_ratio: Optional[float] = None


@dataclass
class StagingCleanupReport:
    """Summary of torn staging file cleanup operations."""
    scanned_count: int = 0
    purged_count: int = 0
    purged_files: List[str] = field(default_factory=list)
    skipped_count: int = 0
    error_count: int = 0
    errors: List[str] = field(default_factory=list)


# -----------------------------------------------------------------------------
# Win32 API Wrapper
# -----------------------------------------------------------------------------
def _win32_move_file(
    src_path: Path,
    dst_path: Path,
    flags: int = MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH | MOVEFILE_COPY_ALLOWED,
) -> Tuple[bool, int]:
    """
    Invokes Win32 MoveFileExW via ctypes.
    Returns: (success: bool, win32_error_code: int)
    """
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        MoveFileExW = kernel32.MoveFileExW
        MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        MoveFileExW.restype = wintypes.BOOL

        src_str = str(src_path.resolve())
        dst_str = str(dst_path.resolve())

        success = MoveFileExW(src_str, dst_str, flags)
        if success:
            return True, ERROR_SUCCESS
        else:
            err = ctypes.GetLastError()
            return False, err
    else:
        # Cross-platform fallback for testing environments
        try:
            os.replace(str(src_path), str(dst_path))
            return True, ERROR_SUCCESS
        except OSError as exc:
            return False, exc.errno if hasattr(exc, "errno") else 1


# -----------------------------------------------------------------------------
# Atomic Staging Manager
# -----------------------------------------------------------------------------
class AtomicStagingManager:
    """
    Governs two-phase atomic artifact promotion and cleanup under Windows filesystem semantics.
    Enforces atomic directory layout:
      - temp/: In-flight, unverified, or intermediate writes
      - canonical/: Authoritative, verified, durable artifacts
    """

    def __init__(
        self,
        base_staging_dir: Union[str, Path] = "data/staging",
        max_replace_retries: int = 5,
        base_delay_ms: float = 50.0,
        backoff_factor: float = 2.0,
    ):
        self.base_staging_dir = Path(base_staging_dir).resolve()
        self.temp_dir = self.base_staging_dir / "temp"
        self.canonical_dir = self.base_staging_dir / "canonical"
        self.max_replace_retries = max(1, max_replace_retries)
        self.base_delay_ms = max(1.0, base_delay_ms)
        self.backoff_factor = max(1.0, backoff_factor)

        # Initialize directory layout
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.canonical_dir.mkdir(parents=True, exist_ok=True)

    # -------------------------------------------------------------------------
    # Image Integrity Verification
    # -------------------------------------------------------------------------
    @staticmethod
    def compute_sha256(path: Union[str, Path]) -> str:
        """Computes SHA-256 checksum over a file in 64KB chunks."""
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()

    @classmethod
    def validate_image_artifact(
        cls,
        image_path: Union[str, Path],
        min_bytes: int = DEFAULT_MIN_IMAGE_BYTES,
        min_width: int = DEFAULT_MIN_WIDTH,
        min_height: int = DEFAULT_MIN_HEIGHT,
        target_aspect_ratio: Optional[float] = TARGET_ASPECT_RATIO,
        aspect_ratio_tolerance: float = DEFAULT_ASPECT_RATIO_TOLERANCE,
    ) -> ImageValidationMetadata:
        """
        Validates artifact existence, non-zero file size, Pillow image structure,
        minimum dimensions, and aspect ratio tolerance.
        Returns: ImageValidationMetadata (file_size_bytes, sha256_checksum) with
                 width, height, aspect_ratio attributes.
        Raises: FileNotFoundError, InvalidArtifactError
        """
        path = Path(image_path)
        if not path.exists():
            raise FileNotFoundError(f"Artifact not found: {path}")

        try:
            file_size = path.stat().st_size
        except OSError as exc:
            raise InvalidArtifactError(f"Cannot stat artifact {path}: {exc}") from exc

        if file_size < min_bytes:
            raise InvalidArtifactError(
                f"Artifact too small: {file_size} bytes (minimum required: {min_bytes} bytes)"
            )

        # Pillow image integrity verification
        try:
            with Image.open(path) as img:
                img.verify()
        except Exception as exc:
            raise InvalidArtifactError(f"Image integrity verification failed for {path}: {exc}") from exc

        # Dimension and aspect-ratio validation (requires re-opening since verify() closes image details)
        try:
            with Image.open(path) as img:
                width, height = img.size
                if width < min_width or height < min_height:
                    raise InvalidArtifactError(
                        f"Image dimensions {width}x{height} below minimum {min_width}x{min_height}"
                    )
                if height == 0:
                    raise InvalidArtifactError(f"Image has invalid height of 0: {path}")

                aspect_ratio = float(width) / float(height)

                if target_aspect_ratio is not None:
                    lower_bound = target_aspect_ratio * (1.0 - aspect_ratio_tolerance)
                    upper_bound = target_aspect_ratio * (1.0 + aspect_ratio_tolerance)
                    if not (lower_bound <= aspect_ratio <= upper_bound):
                        deviation_pct = ((aspect_ratio - target_aspect_ratio) / target_aspect_ratio) * 100.0
                        raise InvalidArtifactError(
                            f"Image aspect ratio {aspect_ratio:.4f} ({width}x{height}, deviation {deviation_pct:+.2f}%) "
                            f"exceeds tolerance ±{aspect_ratio_tolerance * 100:.1f}% for target ratio {target_aspect_ratio:.4f} "
                            f"(allowed range: [{lower_bound:.4f}, {upper_bound:.4f}])"
                        )
        except InvalidArtifactError:
            raise
        except Exception as exc:
            raise InvalidArtifactError(f"Cannot read image dimensions for {path}: {exc}") from exc

        checksum = cls.compute_sha256(path)
        return ImageValidationMetadata(
            file_size=file_size,
            sha256=checksum,
            width=width,
            height=height,
            aspect_ratio=round(aspect_ratio, 4),
        )

    # -------------------------------------------------------------------------
    # Atomic Promotion
    # -------------------------------------------------------------------------
    def promote_artifact(
        self,
        temp_path: Union[str, Path],
        canonical_filename: Optional[str] = None,
        canonical_path: Optional[Union[str, Path]] = None,
        allow_replacement: bool = True,
        min_bytes: int = DEFAULT_MIN_IMAGE_BYTES,
        min_width: int = DEFAULT_MIN_WIDTH,
        min_height: int = DEFAULT_MIN_HEIGHT,
        target_aspect_ratio: Optional[float] = TARGET_ASPECT_RATIO,
        aspect_ratio_tolerance: float = DEFAULT_ASPECT_RATIO_TOLERANCE,
    ) -> StagedArtifact:
        """
        Atomically validates and promotes an artifact from temp/ to canonical/.
        Handles Windows-safe atomic replacement via MoveFileExW with bounded retry.
        """
        source = Path(temp_path).resolve()
        if not source.exists():
            raise FileNotFoundError(f"Source temporary artifact does not exist: {source}")

        # Determine target canonical path
        if canonical_path is not None:
            target = Path(canonical_path).resolve()
        elif canonical_filename is not None:
            target = (self.canonical_dir / canonical_filename).resolve()
        else:
            target = (self.canonical_dir / source.name).resolve()

        target.parent.mkdir(parents=True, exist_ok=True)

        # Step 1: Pre-validation of incoming temporary artifact
        meta = self.validate_image_artifact(
            source,
            min_bytes=min_bytes,
            min_width=min_width,
            min_height=min_height,
            target_aspect_ratio=target_aspect_ratio,
            aspect_ratio_tolerance=aspect_ratio_tolerance,
        )
        file_size, pre_checksum = meta

        # Promotion serialization lock using sidecar .promo_lock
        lock_path = target.with_suffix(target.suffix + ".promo_lock")
        lock_fd: Optional[int] = None
        max_lock_attempts = self.max_replace_retries * 5

        for attempt in range(max_lock_attempts):
            try:
                lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                break
            except (FileExistsError, OSError):
                time.sleep(0.01 * (attempt + 1))

        if lock_fd is None:
            raise StagingLockConflictError(
                f"Could not acquire promotion serialization lock for {target} after {max_lock_attempts} attempts"
            )

        try:
            was_replaced = False

            # Step 2: Handle existing canonical destination
            if target.exists():
                try:
                    exist_meta = self.validate_image_artifact(
                        target,
                        min_bytes=min_bytes,
                        min_width=min_width,
                        min_height=min_height,
                        target_aspect_ratio=target_aspect_ratio,
                        aspect_ratio_tolerance=aspect_ratio_tolerance,
                    )
                    exist_size, exist_checksum = exist_meta
                except Exception as exc:
                    logger.warning(f"[STAGING] Existing canonical artifact is corrupt: {exc}. Replacement authorized.")
                    exist_checksum = None

                if exist_checksum is not None and exist_checksum == pre_checksum:
                    # Idempotent promotion: destination already contains identical verified artifact
                    try:
                        source.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return StagedArtifact(
                        canonical_path=target,
                        file_size_bytes=exist_size,
                        sha256_checksum=exist_checksum,
                        was_replaced=False,
                        is_idempotent=True,
                        width=meta.width,
                        height=meta.height,
                        aspect_ratio=meta.aspect_ratio,
                    )

                if not allow_replacement:
                    raise ArtifactConflictError(
                        f"Canonical artifact already exists with differing checksum at {target} "
                        f"(existing: {exist_checksum}, incoming: {pre_checksum})"
                    )

                was_replaced = True

            # Step 3: Atomic replacement via Win32 MoveFileExW with bounded retry
            move_success = False
            last_win32_error = ERROR_SUCCESS

            for attempt in range(self.max_replace_retries):
                success, err_code = _win32_move_file(
                    source,
                    target,
                    flags=MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH | MOVEFILE_COPY_ALLOWED,
                )
                if success:
                    move_success = True
                    break

                last_win32_error = err_code
                if err_code in TRANSIENT_LOCK_ERRORS:
                    delay_sec = (self.base_delay_ms / 1000.0) * (self.backoff_factor ** attempt)
                    logger.warning(
                        f"[STAGING] Windows lock conflict (Win32 Error: {err_code}) on {target}. "
                        f"Retrying in {delay_sec:.3f}s (attempt {attempt + 1}/{self.max_replace_retries})"
                    )
                    time.sleep(delay_sec)
                else:
                    # Non-retryable error
                    raise StagingAtomicReplaceError(
                        f"Non-retryable Win32 MoveFileExW error ({err_code}) promoting {source} -> {target}"
                    )

            if not move_success:
                raise StagingLockConflictError(
                    f"Exhausted {self.max_replace_retries} retries promoting {source} -> {target} "
                    f"(Final Win32 Error: {last_win32_error})"
                )

            # Step 4: Post-promotion integrity verification
            if not target.exists():
                raise IntegrityVerificationError(f"Target canonical file missing after move: {target}")

            post_size = target.stat().st_size
            post_checksum = self.compute_sha256(target)

            if post_checksum != pre_checksum:
                raise IntegrityVerificationError(
                    f"Post-promotion checksum mismatch for {target}: "
                    f"expected {pre_checksum}, got {post_checksum}"
                )

            return StagedArtifact(
                canonical_path=target,
                file_size_bytes=post_size,
                sha256_checksum=post_checksum,
                was_replaced=was_replaced,
                is_idempotent=False,
                width=meta.width,
                height=meta.height,
                aspect_ratio=meta.aspect_ratio,
            )

        finally:
            if lock_fd is not None:
                try:
                    os.close(lock_fd)
                except OSError:
                    pass
                try:
                    lock_path.unlink(missing_ok=True)
                except OSError:
                    pass

    # -------------------------------------------------------------------------
    # Torn Staging File Cleanup
    # -------------------------------------------------------------------------
    def cleanup_torn_staging_files(
        self,
        max_age_seconds: float = 300.0,
        min_age_seconds: float = 2.0,
    ) -> StagingCleanupReport:
        """
        Purges torn, incomplete, or aged temporary files strictly inside temp_dir.
        Strict Safety Invariants:
          - Never touches canonical_dir under any circumstance.
          - Never deletes newly created files younger than min_age_seconds (concurrent write safety).
        """
        report = StagingCleanupReport()
        now = time.time()

        if not self.temp_dir.exists():
            return report

        for entry in self.temp_dir.iterdir():
            if not entry.is_file():
                continue

            report.scanned_count += 1
            try:
                stat = entry.stat()
                age = now - stat.st_mtime

                # Protection against deleting active in-flight writes
                if age < min_age_seconds:
                    report.skipped_count += 1
                    continue

                is_torn = False

                # Rule 1: Exceeded maximum allowed staging lifetime
                if age >= max_age_seconds:
                    is_torn = True

                # Rule 2: Zero-byte truncated or corrupt temporary files
                if stat.st_size == 0 or entry.suffix in {".tmp", ".scratch"}:
                    is_torn = True
                else:
                    # Rule 3: Unparseable/corrupt image format in temp
                    try:
                        self.validate_image_artifact(entry, target_aspect_ratio=None)
                    except (InvalidArtifactError, Exception):
                        is_torn = True

                if is_torn:
                    try:
                        entry.unlink(missing_ok=True)
                        report.purged_count += 1
                        report.purged_files.append(str(entry.name))
                        logger.info(f"[STAGING] Purged torn staging file: {entry.name} (age={age:.1f}s)")
                    except OSError as exc:
                        report.error_count += 1
                        report.errors.append(f"Failed to unlink {entry.name}: {exc}")
                else:
                    report.skipped_count += 1

            except OSError as exc:
                report.error_count += 1
                report.errors.append(f"Stat failed for {entry.name}: {exc}")

        return report
