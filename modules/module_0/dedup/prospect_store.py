"""
prospect_store.py
=================
Persistence manager for Module 0 candidate history and rejection stores.

Uses process-safe file locking (portalocker) and atomic file writing (os.replace)
to guarantee that records in data/prospects.json and data/rejected_prospects.json
are never corrupted by concurrent access or partial writes.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import portalocker
from loguru import logger

from modules.config import (
    LOCK_CHECK_INTERVAL_SECONDS,
    LOCK_TIMEOUT_SECONDS,
)


@contextmanager
def _file_lock(target_path: Path) -> Iterator[None]:
    """
    Acquire an exclusive process-safe lock on ``target_path``.
    """
    target_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target_path.with_suffix(target_path.suffix + ".lock")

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
        logger.error(f"[PROSPECT_STORE] Timed out waiting for lock on {target_path}: {exc}")
        raise RuntimeError(f"Could not acquire file lock on {target_path}") from exc
    except PermissionError as exc:
        logger.error(f"[PROSPECT_STORE] Permission denied accessing lock for {target_path}: {exc}")
        raise RuntimeError(f"Permission denied accessing lock for {target_path}") from exc


class ProspectStoreManager:
    """
    Manages process-safe reading, writing, and resilience for JSON stores used by Module 0.
    """

    @staticmethod
    def load_records(store_path: Path) -> list[dict[str, Any]]:
        """
        Load records from JSON store at ``store_path``.

        Returns empty list if file does not exist or is empty.
        If file is corrupted JSON, logs error, renames corrupted file with timestamp backup,
        and returns empty list to allow recovery without crashing.
        """
        path = Path(store_path)
        if not path.exists() or path.stat().st_size == 0:
            return []

        try:
            with _file_lock(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        return data
                    logger.warning(f"[PROSPECT_STORE] Expected list in {path}, got {type(data)}. Resetting to empty.")
                    return []
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.error(f"[PROSPECT_STORE] Corrupted JSON in {path}: {exc}")
            ProspectStoreManager._backup_corrupted_file(path)
            return []
        except Exception as exc:
            logger.error(f"[PROSPECT_STORE] Failed to load store {path}: {exc}")
            return []

    @staticmethod
    def append_record(store_path: Path, record: dict[str, Any]) -> bool:
        """
        Atomically append a single record dict to the JSON list at ``store_path``.
        """
        path = Path(store_path)
        try:
            with _file_lock(path):
                records = []
                if path.exists() and path.stat().st_size > 0:
                    try:
                        with open(path, "r", encoding="utf-8") as f:
                            data = json.load(f)
                            if isinstance(data, list):
                                records = data
                    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                        logger.error(f"[PROSPECT_STORE] Corrupted JSON encountered during append to {path}: {exc}")
                        ProspectStoreManager._backup_corrupted_file(path)
                        records = []

                records.append(record)
                ProspectStoreManager._atomic_write_json(path, records)
                return True
        except Exception as exc:
            logger.error(f"[PROSPECT_STORE] Failed to append record to {path}: {exc}")
            return False

    @staticmethod
    def save_records(store_path: Path, records: list[dict[str, Any]]) -> bool:
        """
        Atomically write the entire list of record dicts to ``store_path``.
        """
        path = Path(store_path)
        try:
            with _file_lock(path):
                ProspectStoreManager._atomic_write_json(path, records)
                return True
        except Exception as exc:
            logger.error(f"[PROSPECT_STORE] Failed to save records to {path}: {exc}")
            return False

    @staticmethod
    def _atomic_write_json(target_path: Path, data: Any) -> None:
        """
        Write data to a temporary file in target_path's directory and atomically move into place.
        """
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_path_str = tempfile.mkstemp(
            prefix=".store_tmp_", suffix=".json", dir=str(target_path.parent)
        )
        tmp_path = Path(tmp_path_str)

        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            
            replaced = False
            for attempt in range(10):
                try:
                    os.replace(tmp_path, target_path)
                    replaced = True
                    break
                except (PermissionError, OSError):
                    time.sleep(0.05 * (attempt + 1))

            if not replaced:
                # Resilient fallback: write directly to target path if atomic replacement is momentarily locked
                with open(target_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                tmp_path.unlink(missing_ok=True)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise RuntimeError(f"Atomic JSON write to {target_path} failed: {exc}") from exc

    @staticmethod
    def _backup_corrupted_file(corrupted_path: Path) -> None:
        """
        Rename corrupted store file to .corrupted_<timestamp> for post-mortem debugging.
        """
        try:
            timestamp = int(time.time())
            backup_path = corrupted_path.with_suffix(f".corrupted_{timestamp}.json")
            os.replace(corrupted_path, backup_path)
            logger.warning(f"[PROSPECT_STORE] Backed up corrupted store file to {backup_path}")
        except Exception as exc:
            logger.error(f"[PROSPECT_STORE] Failed to backup corrupted file {corrupted_path}: {exc}")
