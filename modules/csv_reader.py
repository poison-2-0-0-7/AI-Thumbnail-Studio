"""
csv_reader.py
==============

Module 1 — CSV Reader for the YouTube Thumbnail Outreach Automation system.

This module owns all reading and writing of the ``creators.csv`` lead
file. The CSV is the single source of truth for two fields only:
``email`` and ``video_url``. Every other attribute of a creator
(channel name, thumbnail URL, video title, etc.) is intentionally left
to be discovered by later modules from the YouTube video URL — storing
that information here would create duplicate sources of truth and
tightly couple this module to YouTube's API surface.

Public API
----------
- :class:`Creator` — immutable record representing one lead.
- :func:`load_all_creators` — read every valid creator from the CSV.
- :func:`add_creator` — append a new creator, rejecting duplicates.
- :func:`remove_creator` — delete a creator by email.
- :func:`get_creator` — fetch a single creator by email.

Design principles
------------------
- **Never crash the caller.** Every public function catches and logs
  its own failures and returns a safe default (``[]``, ``False``, or
  ``None``) rather than propagating an exception. Custom exceptions
  are still raised internally by the validation/IO layer so that the
  failure mode is precise and testable in isolation.
- **Atomic writes.** Every write goes to a temporary file in the same
  directory as the target CSV and is then moved into place with
  ``os.replace``, which is atomic on POSIX and Windows. A reader can
  never observe a half-written file.
- **Process-safe locking.** All reads and writes are wrapped in an
  exclusive ``portalocker`` file lock so that concurrent modules (or
  multiple instances of this module) cannot race on the same CSV.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Union

import pandas as pd
import portalocker

from modules.config import (
    CSV_COLUMNS,
    CSV_ENCODING,
    DEFAULT_CSV_PATH,
    LOCK_CHECK_INTERVAL_SECONDS,
    LOCK_TIMEOUT_SECONDS,
    LOG_DATE_FORMAT,
    LOG_DIR,
    LOG_FORMAT,
    MODULE1_LOG_PATH,
    EMAIL_PATTERN,
    YOUTUBE_URL_PATTERN,
)

PathLike = Union[str, Path]

# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------


class CSVReaderError(Exception):
    """Base class for all exceptions raised by this module."""


class CSVValidationError(CSVReaderError):
    """Raised when a row or schema fails validation."""


class InvalidEmailError(CSVValidationError):
    """Raised when an email address fails validation."""


class InvalidYouTubeURLError(CSVValidationError):
    """Raised when a YouTube URL fails validation."""


class DuplicateCreatorError(CSVReaderError):
    """Raised when an email or video URL already exists in the CSV."""


class CSVAccessError(CSVReaderError):
    """Raised for filesystem-level failures: permissions, lock timeouts."""


class CSVCorruptionError(CSVReaderError):
    """Raised when the CSV file cannot be parsed or its schema is wrong."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Creator:
    """
    An immutable record representing a single outreach lead.

    Attributes:
        email: Contact email address for outreach.
        video_url: A YouTube video URL belonging to the creator's
            channel. This is the single source of truth from which all
            other channel metadata is derived by later modules.
    """

    email: str
    video_url: str


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------


def _setup_logger() -> logging.Logger:
    """
    Configure and return the module-level logger.

    Idempotent: calling this more than once (e.g. across repeated test
    imports) will not attach duplicate handlers to the logger.

    Returns:
        A :class:`logging.Logger` writing to ``logs/module1.log``.
    """
    logger = logging.getLogger("module1.csv_reader")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    if not logger.handlers:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(MODULE1_LOG_PATH, encoding=CSV_ENCODING)
        file_handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter(fmt=LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


_logger = _setup_logger()


# ---------------------------------------------------------------------------
# File locking
# ---------------------------------------------------------------------------


@contextmanager
def _file_lock(csv_path: Path) -> Iterator[None]:
    """
    Acquire an exclusive, process-safe lock on ``csv_path``.
    """
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    lock_path = csv_path.with_suffix(csv_path.suffix + ".lock")

    try:
        with portalocker.Lock(
            str(lock_path),
            mode="a+",
            timeout=LOCK_TIMEOUT_SECONDS,
            check_interval=LOCK_CHECK_INTERVAL_SECONDS,
            flags=portalocker.LOCK_EX | portalocker.LOCK_NB,
        ):
            yield

    except portalocker.exceptions.LockException as exc:
        _logger.error("Timed out waiting for file lock on %s: %s", csv_path, exc)
        raise CSVAccessError(f"Could not acquire lock on {csv_path}") from exc

    except PermissionError as exc:
        _logger.error("Permission denied accessing %s: %s", csv_path, exc)
        raise CSVAccessError(f"Permission denied accessing {csv_path}") from exc


# ---------------------------------------------------------------------------
# CSV initialization
# ---------------------------------------------------------------------------


def _initialize_csv(csv_path: Path) -> None:
    """
    Create ``csv_path`` with the correct header row if it does not
    already exist, is empty, or has corrupted/invalid headers.

    Must be called while holding the lock for ``csv_path`` to avoid a
    race between two processes both attempting to create the file.

    Args:
        csv_path: Path to the CSV file.
    """
    needs_header = True
    if csv_path.exists() and csv_path.stat().st_size > 0:
        try:
            df_head = pd.read_csv(
                csv_path,
                nrows=0,
                dtype=str,
                keep_default_na=False,
                na_filter=False,
                encoding=CSV_ENCODING,
            )
            if set(CSV_COLUMNS).issubset(set(df_head.columns)):
                needs_header = False
        except Exception:
            needs_header = True

    if needs_header:
        empty_df = pd.DataFrame(columns=CSV_COLUMNS)
        _atomic_write(csv_path, empty_df)
        _logger.info("Initialized new CSV with headers at %s", csv_path)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _validate_email(email: str) -> bool:
    """
    Check whether ``email`` is a syntactically valid email address.

    Args:
        email: The email address to validate.

    Returns:
        True if valid, False otherwise.
    """
    if not email:
        return False
    return re.match(EMAIL_PATTERN, email.strip()) is not None


def normalize_youtube_url(url: str) -> str:
    """
    Normalize YouTube URLs into canonical watch URLs.

    Transforms:
        https://www.youtube.com/shorts/<VIDEO_ID> -> https://www.youtube.com/watch?v=<VIDEO_ID>
        https://youtube.com/shorts/<VIDEO_ID> -> https://www.youtube.com/watch?v=<VIDEO_ID>

    Preserves standard watch and youtu.be URLs unchanged:
        https://www.youtube.com/watch?v=<VIDEO_ID>
        https://youtu.be/<VIDEO_ID>

    Handles optional query parameters and fragments safely.
    """
    if not url or not str(url).strip():
        return ""
    clean = str(url).strip()
    match = re.match(YOUTUBE_URL_PATTERN, clean)
    if not match:
        return clean
    shorts_id = match.groupdict().get("id_shorts")
    if shorts_id:
        return f"https://www.youtube.com/watch?v={shorts_id}"
    return clean


def _validate_youtube_url(url: str) -> bool:
    """
    Check whether ``url`` matches one of the accepted YouTube video URL
    formats (``youtube.com/watch?v=``, ``www.youtube.com/watch?v=``,
    ``youtube.com/shorts/``, or ``youtu.be/``).

    This performs syntactic validation only. It never makes a network
    request and never extracts the video ID for use elsewhere; that is
    the responsibility of a later module.

    Args:
        url: The URL to validate.

    Returns:
        True if valid, False otherwise.
    """
    if not url:
        return False
    return re.match(YOUTUBE_URL_PATTERN, url.strip()) is not None


def _validate_row(row: dict) -> bool:
    """
    Validate a single raw CSV row (as a dict of strings).

    Checks, in order: required fields present and non-empty, valid
    email, valid YouTube URL. Each failure is logged at WARNING level
    with the offending row's email (if available) so that data-quality
    issues are visible without halting the load.

    Args:
        row: Mapping of column name to raw string value.

    Returns:
        True if the row is valid and safe to convert into a
        :class:`Creator`, False otherwise.
    """
    email = str(row.get("email", "")).strip()
    video_url = str(row.get("video_url", "")).strip()

    if not email:
        _logger.warning("Skipping row: missing email (video_url=%r)", video_url)
        return False

    if not video_url:
        _logger.warning("Skipping row email=%s: missing video_url", email)
        return False

    if not _validate_email(email):
        _logger.warning("Skipping row: invalid email %r", email)
        return False

    if not _validate_youtube_url(video_url):
        _logger.warning(
            "Skipping row email=%s: invalid YouTube URL %r", email, video_url
        )
        return False

    return True


def _validate_schema(df: pd.DataFrame) -> None:
    """
    Verify that ``df`` has exactly the expected columns.

    Args:
        df: The DataFrame loaded from the CSV.

    Raises:
        CSVCorruptionError: If the columns do not match
            :data:`config.CSV_COLUMNS`.
    """
    if not set(CSV_COLUMNS).issubset(set(df.columns)):
        raise CSVCorruptionError(
            f"CSV schema mismatch. Expected required columns {CSV_COLUMNS}, got {actual_columns}"
        )


# ---------------------------------------------------------------------------
# DataFrame <-> Creator conversion
# ---------------------------------------------------------------------------


def _dataframe_to_creator(row: dict) -> Optional[Creator]:
    """
    Convert a single validated raw row into a :class:`Creator`.

    Args:
        row: Mapping of column name to raw string value. Assumed to
            have already passed :func:`_validate_row`.

    Returns:
        A :class:`Creator` instance, or None if the row is invalid.
    """
    if not _validate_row(row):
        return None
    raw_url = str(row["video_url"]).strip()
    return Creator(
        email=str(row["email"]).strip(),
        video_url=normalize_youtube_url(raw_url),
    )


def _dataframe_to_creators(df: pd.DataFrame) -> list[Creator]:
    """
    Convert every row of ``df`` into :class:`Creator` instances,
    skipping (and logging) any row that fails validation.

    Args:
        df: DataFrame already confirmed to match the expected schema.

    Returns:
        List of valid :class:`Creator` objects, in file order.
    """
    creators: list[Creator] = []
    skipped = 0

    for record in df.to_dict(orient="records"):
        creator = _dataframe_to_creator(record)
        if creator is not None:
            creators.append(creator)
        else:
            skipped += 1

    _logger.info(
        "Converted %d valid creators, skipped %d invalid rows",
        len(creators),
        skipped,
    )
    return creators


# ---------------------------------------------------------------------------
# Low-level I/O
# ---------------------------------------------------------------------------


def _read_dataframe(csv_path: Path) -> pd.DataFrame:
    """
    Read the raw CSV at ``csv_path`` into a DataFrame of strings.

    Must be called while holding the lock for ``csv_path``.

    Args:
        csv_path: Path to the CSV file. Assumed to already exist.

    Returns:
        DataFrame with all values read as strings (no type inference,
        no NaN coercion), preserving values exactly as they appear in
        the file.

    Raises:
        CSVCorruptionError: If the file cannot be parsed as CSV, the
            schema does not match, or the bytes are not valid UTF-8.
    """
    try:
        df = pd.read_csv(
            csv_path,
            dtype=str,
            keep_default_na=False,
            na_filter=False,
            encoding=CSV_ENCODING,
        )
    except pd.errors.EmptyDataError:
        # File exists but has no header at all (e.g. truncated to 0
        # bytes between our existence check and the read). Treat as an
        # empty, schema-correct table.
        return pd.DataFrame(columns=CSV_COLUMNS)
    except pd.errors.ParserError as exc:
        raise CSVCorruptionError(f"Could not parse CSV at {csv_path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise CSVCorruptionError(
            f"CSV at {csv_path} is not valid UTF-8: {exc}"
        ) from exc

    _validate_schema(df)
    return df


def _atomic_write(csv_path: Path, df: pd.DataFrame) -> None:
    """
    Write ``df`` to ``csv_path`` atomically.

    The DataFrame is first written to a temporary file in the same
    directory as ``csv_path`` (so that the subsequent move is on the
    same filesystem and therefore atomic), then moved into place with
    ``os.replace``. Any reader of ``csv_path`` will see either the old
    file or the fully-written new file, never a partial write.

    Must be called while holding the lock for ``csv_path``.

    Args:
        csv_path: Destination path for the CSV.
        df: DataFrame to write, expected to match :data:`CSV_COLUMNS`.

    Raises:
        CSVAccessError: If the write fails due to a filesystem error.
    """
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_path_str = tempfile.mkstemp(
        prefix=".creators_tmp_", suffix=".csv", dir=str(csv_path.parent)
    )
    tmp_path = Path(tmp_path_str)
    try:
        os.close(tmp_fd)
        cols = [c for c in CSV_COLUMNS if c in df.columns] + [c for c in df.columns if c not in CSV_COLUMNS]
        df.to_csv(tmp_path, columns=cols if cols else None, index=False, encoding=CSV_ENCODING)
        os.replace(tmp_path, csv_path)
    except OSError as exc:
        _logger.error("Atomic write to %s failed: %s", csv_path, exc)
        raise CSVAccessError(f"Failed to write CSV at {csv_path}: {exc}") from exc
    finally:
        tmp_path.unlink(missing_ok=True)


def _write_dataframe(csv_path: Path, df: pd.DataFrame) -> None:
    """
    Validate and persist ``df`` as the new contents of ``csv_path``.

    Must be called while holding the lock for ``csv_path``.

    Args:
        csv_path: Destination path for the CSV.
        df: DataFrame to write.
    """
    _validate_schema(df)
    _atomic_write(csv_path, df)


# ---------------------------------------------------------------------------
# Duplicate checking
# ---------------------------------------------------------------------------


def _check_duplicates(df: pd.DataFrame, creator: Creator) -> None:
    """
    Verify that ``creator`` does not collide with any existing row in
    ``df`` on email or video_url.

    Args:
        df: Current contents of the CSV.
        creator: The candidate creator to check.

    Raises:
        DuplicateCreatorError: If email or video_url already
            exists in ``df``.
    """
    if (df["email"].str.lower() == creator.email.lower()).any():
        _logger.warning("Duplicate email rejected: %s", creator.email)
        raise DuplicateCreatorError(f"Duplicate email: {creator.email}")

    if (df["video_url"] == creator.video_url).any():
        _logger.warning("Duplicate video_url rejected: %s", creator.video_url)
        raise DuplicateCreatorError(f"Duplicate video_url: {creator.video_url}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_all_creators(csv_path: PathLike) -> list[Creator]:
    """
    Load every valid creator from the CSV at ``csv_path``.

    Creates the CSV (with headers) if it does not exist. Malformed or
    invalid rows are skipped and logged rather than raised; this
    function never raises an exception to the caller.

    Args:
        csv_path: Path to the creators CSV file.

    Returns:
        A list of valid :class:`Creator` objects, in file order. Empty
        list if the file has no valid rows, is newly created, or any
        error occurs while reading it.
    """
    path = Path(csv_path)
    _logger.info("Loading creators from %s", path)

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)
            creators = _dataframe_to_creators(df)
        _logger.info("Load complete: %d creators loaded from %s", len(creators), path)
        return creators

    except CSVCorruptionError as exc:
        _logger.error("CSV corruption while loading %s: %s", path, exc)
        return []
    except CSVAccessError as exc:
        _logger.error("Access error while loading %s: %s", path, exc)
        return []
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        _logger.exception("Unexpected error while loading %s: %s", path, exc)
        return []


def add_creator_detailed(csv_path: PathLike, creator: Creator) -> Tuple[str, str]:
    """
    Append ``creator`` to the CSV at ``csv_path`` returning structured status:
    ("SUCCESS", message), ("DUPLICATE", message), or ("FAILURE", message).
    If a row for video_url already exists in creators.csv with an empty email,
    updates its email field cleanly without throwing a duplicate error.
    """
    path = Path(csv_path)

    candidate_row = {
        "email": creator.email,
        "video_url": creator.video_url,
    }
    if not _validate_row(candidate_row):
        msg = f"Invalid creator data (email='{creator.email}', video_url='{creator.video_url}')"
        _logger.warning("add_creator rejected invalid creator: %r", creator)
        return "FAILURE", msg

    url_str = normalize_youtube_url(str(creator.video_url).strip())
    vid_match = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})|shorts/([a-zA-Z0-9_-]{11})|youtu\.be/([a-zA-Z0-9_-]{11})", url_str)
    target_vid = (
        (vid_match.group(1) or vid_match.group(2) or vid_match.group(3))
        if vid_match
        else (url_str if len(url_str) == 11 and re.match(r"^[A-Za-z0-9_-]{11}$", url_str) else None)
    )

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)

            def _url_matches(existing_url: str) -> bool:
                ex = str(existing_url).strip()
                if not ex:
                    return False
                if ex == url_str or normalize_youtube_url(ex) == url_str:
                    return True
                if target_vid and target_vid in ex:
                    return True
                return False

            if not df.empty:
                mask = df["video_url"].apply(_url_matches)
                if mask.any():
                    existing_email = str(df.loc[mask, "email"].values[0]).strip()
                    if not existing_email or existing_email.lower() == creator.email.lower():
                        df.loc[mask, "email"] = creator.email
                        _write_dataframe(path, df)
                        _logger.info("Updated existing creator row in creators.csv with email=%s video_url=%s", creator.email, creator.video_url)
                        return "SUCCESS", f"Updated creator email={creator.email}"
                    else:
                        msg = f"Duplicate video_url: {creator.video_url} with existing email '{existing_email}'"
                        _logger.warning("add_creator rejected duplicate: %s", msg)
                        return "DUPLICATE", msg

            cols = list(df.columns) if not df.empty else list(CSV_COLUMNS)
            candidate_row = {col: "" for col in cols}
            candidate_row["email"] = creator.email
            candidate_row["video_url"] = url_str

            _check_duplicates(df, Creator(email=creator.email, video_url=url_str))

            new_row = pd.DataFrame([candidate_row], columns=cols)
            updated_df = pd.concat([df, new_row], ignore_index=True)
            _write_dataframe(path, updated_df)

        _logger.info("Added creator email=%s", creator.email)
        return "SUCCESS", f"Added creator email={creator.email}"

    except DuplicateCreatorError as exc:
        msg = f"Duplicate creator in CSV for email={creator.email}: {exc}"
        _logger.warning("add_creator failed for email=%s: %s", creator.email, exc)
        return "DUPLICATE", msg
    except (CSVCorruptionError, CSVAccessError) as exc:
        msg = f"CSV I/O error for email={creator.email}: {exc}"
        _logger.error("add_creator failed for email=%s: %s", creator.email, exc)
        return "FAILURE", msg
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        msg = f"Unexpected error adding creator email={creator.email}: {exc}"
        _logger.exception(
            "Unexpected error adding creator email=%s: %s", creator.email, exc
        )
        return "FAILURE", msg


def add_creator(csv_path: PathLike, creator: Creator) -> bool:
    """
    Append ``creator`` to the CSV at ``csv_path``.

    Returns:
        True if creator was successfully added, False otherwise.
    """
    status, _ = add_creator_detailed(csv_path, creator)
    return status == "SUCCESS"


def remove_creator(csv_path: PathLike, email: str) -> bool:
    """
    Remove the creator with the given ``email`` from the CSV.

    Matching is case-insensitive, consistent with the email uniqueness
    check performed in :func:`_check_duplicates`.

    Args:
        csv_path: Path to the creators CSV file.
        email: The email address of the creator to remove.

    Returns:
        True if a matching creator was found and removed, False if no
        match was found or any error occurred.
    """
    path = Path(csv_path)
    target_email = str(email).strip()

    if not target_email:
        _logger.warning("remove_creator rejected empty email")
        return False

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)

            mask = df["email"].str.lower() == target_email.lower()
            if not mask.any():
                _logger.info("remove_creator: no match for email=%s", target_email)
                return False

            updated_df = df.loc[~mask].reset_index(drop=True)
            _write_dataframe(path, updated_df)

        _logger.info("Removed creator email=%s", target_email)
        return True

    except (CSVCorruptionError, CSVAccessError) as exc:
        _logger.error("remove_creator failed for email=%s: %s", target_email, exc)
        return False
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        _logger.exception(
            "Unexpected error removing creator email=%s: %s", target_email, exc
        )
        return False


def add_creator_by_video_url(csv_path: PathLike, video_url: str, email: str = "") -> bool:
    """
    Safely append a creator by video_url to creators.csv if not already present.
    If video_url (or extracted 11-char video_id) already exists in creators.csv,
    preserves existing row data (including any existing email or extra fields) without overwriting.
    Operation is process-safe (using portalocker file lock) and atomic (using temp file replacement).
    Operation is idempotent: if matching row exists, logs cleanly and returns True.

    Args:
        csv_path: Path to the creators CSV file.
        video_url: The YouTube video URL (or video ID string) to add.
        email: Optional email address string (defaults to empty string).

    Returns:
        True if creator was added or was already present, False if error occurred.
    """
    path = Path(csv_path)
    url_str = normalize_youtube_url(str(video_url).strip())

    if not url_str:
        _logger.warning("add_creator_by_video_url rejected empty video_url")
        return False

    # Extract 11-char video_id if possible
    vid_match = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})|shorts/([a-zA-Z0-9_-]{11})|youtu\.be/([a-zA-Z0-9_-]{11})", url_str)
    target_vid = (
        (vid_match.group(1) or vid_match.group(2) or vid_match.group(3))
        if vid_match
        else (url_str if len(url_str) == 11 and re.match(r"^[A-Za-z0-9_-]{11}$", url_str) else None)
    )

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)

            def _url_matches(existing_url: str) -> bool:
                ex = str(existing_url).strip()
                if not ex:
                    return False
                if ex == url_str or normalize_youtube_url(ex) == url_str:
                    return True
                if target_vid and target_vid in ex:
                    return True
                return False

            if not df.empty and df["video_url"].apply(_url_matches).any():
                _logger.info("[CSV_LIFECYCLE] Creator video_url=%s (video_id=%s) already present in creators.csv", url_str, target_vid)
                return True

            cols = list(df.columns) if not df.empty else list(CSV_COLUMNS)
            new_row = {col: "" for col in cols}
            new_row["video_url"] = url_str if ("youtube.com" in url_str or "youtu.be" in url_str) else f"https://www.youtube.com/watch?v={url_str}"
            new_row["email"] = str(email).strip()

            new_df = pd.DataFrame([new_row], columns=cols)
            updated_df = pd.concat([df, new_df], ignore_index=True)
            _write_dataframe(path, updated_df)

        _logger.info("[CSV_LIFECYCLE] Successfully added creator to creators.csv video_url=%s", url_str)
        return True

    except (CSVCorruptionError, CSVAccessError) as exc:
        _logger.error("[CSV_LIFECYCLE][ERROR] Failed to add creator to creators.csv video_url=%s: %s", url_str, exc)
        return False
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        _logger.exception(
            "[CSV_LIFECYCLE][ERROR] Unexpected error adding creator to creators.csv video_url=%s: %s", url_str, exc
        )
        return False


def reset_creators_csv_header_only(csv_path: PathLike = DEFAULT_CSV_PATH) -> bool:
    """
    Process-locked and atomic reset of creators.csv to canonical header-only ('email,video_url').
    Clears all previous session rows safely without deleting the file.
    """
    path = Path(csv_path)
    try:
        with _file_lock(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            cols = ["email", "video_url"]
            empty_df = pd.DataFrame(columns=cols)
            _write_dataframe(path, empty_df)
        _logger.info("[CSV_LIFECYCLE] Reset creators.csv to header-only for new TAI session: %s", path)
        return True
    except Exception as exc:  # noqa: BLE001
        _logger.error("[CSV_LIFECYCLE][ERROR] Failed to reset creators.csv header: %s", exc)
        return False


def remove_creator_by_video_id(csv_path: PathLike, video_id: str) -> bool:
    """
    Remove the creator with the given ``video_id`` from the CSV at ``csv_path``.

    Matches ``video_id`` against the ``video_url`` column in creators.csv.
    Operation is process-safe (using portalocker file lock) and atomic (using temp file replacement).
    Operation is idempotent: if no matching row exists, logs cleanly and returns True.

    Args:
        csv_path: Path to the creators CSV file.
        video_id: The 11-character YouTube video ID to remove.

    Returns:
        True if matching creator was removed or was already absent, False if error occurred.
    """
    path = Path(csv_path)
    target_vid = str(video_id).strip()

    if not target_vid:
        _logger.warning("remove_creator_by_video_id rejected empty video_id")
        return False

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)

            if df.empty:
                _logger.info("[CSV_LIFECYCLE] Creator already absent from creators.csv video_id=%s", target_vid)
                return True

            def _url_matches(url: str) -> bool:
                url_str = str(url).strip()
                if not url_str:
                    return False
                return target_vid in url_str

            mask = df["video_url"].apply(_url_matches)
            if not mask.any():
                _logger.info("[CSV_LIFECYCLE] Creator already absent from creators.csv video_id=%s", target_vid)
                return True

            updated_df = df.loc[~mask].reset_index(drop=True)
            _write_dataframe(path, updated_df)

        _logger.info("[CSV_LIFECYCLE] Successfully removed creator from creators.csv video_id=%s", target_vid)
        return True

    except (CSVCorruptionError, CSVAccessError) as exc:
        _logger.error("[CSV_LIFECYCLE][ERROR] Failed to remove creator from creators.csv video_id=%s: %s", target_vid, exc)
        return False
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        _logger.exception(
            "[CSV_LIFECYCLE][ERROR] Unexpected error removing creator from creators.csv video_id=%s: %s", target_vid, exc
        )
        return False


def get_creator(csv_path: PathLike, email: str) -> Optional[Creator]:
    """
    Fetch a single creator by email.

    Matching is case-insensitive, consistent with the email uniqueness
    check performed in :func:`_check_duplicates`.

    Args:
        csv_path: Path to the creators CSV file.
        email: The email address of the creator to fetch.

    Returns:
        The matching :class:`Creator`, or None if not found or any
        error occurred while reading the CSV.
    """
    path = Path(csv_path)
    target_email = str(email).strip()

    if not target_email:
        _logger.warning("get_creator rejected empty email")
        return None

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)
            matches = df.loc[df["email"].str.lower() == target_email.lower()]

        if matches.empty:
            _logger.info("get_creator: no match for email=%s", target_email)
            return None

        creator = _dataframe_to_creator(matches.iloc[0].to_dict())
        if creator is None:
            _logger.warning(
                "get_creator: row for email=%s exists but failed validation",
                target_email,
            )
        return creator

    except (CSVCorruptionError, CSVAccessError) as exc:
        _logger.error("get_creator failed for email=%s: %s", target_email, exc)
        return None
    except Exception as exc:  # noqa: BLE001 - last-resort safety net
        _logger.exception(
            "Unexpected error getting creator email=%s: %s", target_email, exc
        )
        return None


def update_creator_email(csv_path: PathLike, video_id_or_url: str, email: str) -> bool:
    """
    Finds existing creator row in creators.csv matching video_id_or_url
    and updates its 'email' column to email.
    Preserves all other columns and rows intact.
    Process-locked (portalocker) and atomic.
    """
    path = Path(csv_path)
    target_str = str(video_id_or_url).strip()
    target_email = str(email).strip()

    if not target_str:
        _logger.warning("update_creator_email rejected empty video_id_or_url")
        return False

    vid_match = re.search(r"(?:v=|\/shorts\/|youtu\.be\/|embed\/)([a-zA-Z0-9_-]+)", target_str)
    target_vid = vid_match.group(1) if vid_match else target_str

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)

            if df.empty:
                _logger.warning("update_creator_email: CSV is empty for video_id_or_url=%s", target_str)
                return False

            def _url_matches(url: str) -> bool:
                url_str = str(url).strip()
                if not url_str:
                    return False
                if url_str == target_str or normalize_youtube_url(url_str) == normalize_youtube_url(target_str):
                    return True
                if target_vid and target_vid in url_str:
                    return True
                return False

            mask = df["video_url"].apply(_url_matches)
            if not mask.any():
                _logger.warning("update_creator_email: no matching row for video_id_or_url=%s", target_str)
                return False

            df.loc[mask, "email"] = target_email
            _write_dataframe(path, df)

        _logger.info("Successfully updated creator email=%s for video_id_or_url=%s", target_email, target_str)
        return True

    except (CSVCorruptionError, CSVAccessError) as exc:
        _logger.error("update_creator_email failed for video_id_or_url=%s: %s", target_str, exc)
        return False
    except Exception as exc:  # noqa: BLE001
        _logger.exception("Unexpected error updating creator email for video_id_or_url=%s: %s", target_str, exc)
        return False


def find_existing_creator_by_email(csv_path: PathLike, email: str, exclude_video_id: str = "") -> Optional[Dict[str, str]]:
    """
    Checks if email (case-insensitive) is already present in creators.csv for a different creator.
    Returns the matching creator row dict if found, or None.
    """
    path = Path(csv_path)
    target_email = str(email).strip()

    if not target_email or not path.exists():
        return None

    try:
        with _file_lock(path):
            _initialize_csv(path)
            df = _read_dataframe(path)

            if df.empty or "email" not in df.columns:
                return None

            mask = df["email"].str.strip().str.lower() == target_email.lower()
            if not mask.any():
                return None

            matching_rows = df.loc[mask].to_dict(orient="records")
            for row in matching_rows:
                row_vid = str(row.get("video_url", ""))
                if exclude_video_id and exclude_video_id in row_vid:
                    continue
                return row

        return None
    except Exception as exc:
        _logger.warning("find_existing_creator_by_email error: %s", exc)
        return None

